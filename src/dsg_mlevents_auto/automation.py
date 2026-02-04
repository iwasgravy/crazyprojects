from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .ui import show_filters_modal


@dataclass(frozen=True)
class SearchResult:
    payload_paths: list[str]


def _artifacts_day_dir() -> Path:
    today = datetime.now().strftime("%Y-%m-%d")
    return Path("artifacts") / today


def _artifacts_run_dir(day_dir: Path, store: str, search_type: str, apply_filters: bool) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filters_label = "Filters" if apply_filters else "No_Filters"
    name = f"{timestamp}-run-{store}-{search_type}-{filters_label}"
    return day_dir / name


def _sanitize_type(value: str | None) -> str:
    if not value:
        return "unknown"
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in value.strip())
    safe = safe.strip("-_")
    return safe or "unknown"


def _payload_file_path(day_dir: Path, index: int, event_type: str | None) -> Path:
    timestamp = datetime.now().strftime("%H%M%S")
    suffix = _sanitize_type(event_type)
    return day_dir / f"mlv1-events-{timestamp}-{index:03d}-{suffix}.json"


def _find_search_box(page):
    candidates = []

    try:
        candidates.append(page.get_by_role("searchbox"))
    except Exception:
        pass

    candidates.extend(
        [
            page.locator("input[type='search']"),
            page.locator("input[placeholder*='search' i]"),
            page.locator("input[name*='search' i]"),
            page.locator("input[id*='search' i]"),
            page.locator("[data-testid*='search' i] input"),
        ]
    )

    for locator in candidates:
        try:
            if locator.count() == 0:
                continue
            first = locator.first
            first.wait_for(state="visible", timeout=5000)
            return first
        except PlaywrightTimeoutError:
            continue

    return None


def _extract_request_payload(request) -> dict:
    parsed = urlparse(request.url)
    query_params = {k: v for k, v in parse_qs(parsed.query).items()}
    payload = None
    raw_payload = None

    try:
        payload = request.post_data_json
    except Exception:
        payload = None

    if payload is None:
        raw_payload = request.post_data

    return {
        "url": request.url,
        "method": request.method,
        "query_params": query_params,
        "payload": payload,
        "raw_payload": raw_payload,
    }




def _apply_filters(page, selections: dict[str, list[str]]) -> bool:
    if not selections:
        return False
    applied = False
    for facet_name, values in selections.items():
        if not values:
            continue
        facet_locator = page.get_by_text(facet_name, exact=True).first
        try:
            facet_locator.scroll_into_view_if_needed()
        except Exception:
            pass
        container = None
        try:
            container = facet_locator.locator("xpath=ancestor::div[1]")
        except Exception:
            container = None
        for value in values:
            value_locator = None
            if container is not None and container.count() > 0:
                value_locator = container.get_by_text(value, exact=True)
            if value_locator is None or value_locator.count() == 0:
                value_locator = page.get_by_text(value, exact=True)
            try:
                value_locator.first.scroll_into_view_if_needed()
                value_locator.first.click()
                applied = True
            except Exception:
                continue
    return applied


def _apply_size_if_needed(page, size_value: str, default_size: str = "48") -> bool:
    if not size_value or size_value == default_size:
        return False

    view_locators = [
        page.get_by_role("combobox", name="Size"),
        page.get_by_role("button", name="Size"),
        page.get_by_label("Size"),
        page.get_by_role("combobox", name="View"),
        page.get_by_role("button", name="View"),
        page.get_by_label("View"),
        page.locator("select[name*='view' i]"),
        page.locator("select[id*='view' i]"),
        page.locator("[data-testid*='view' i]"),
    ]

    dropdown = None
    for locator in view_locators:
        try:
            if locator.count() == 0:
                continue
            first = locator.first
            first.wait_for(state="visible", timeout=5000)
            dropdown = first
            break
        except PlaywrightTimeoutError:
            continue

    if dropdown is None:
        return False

    try:
        tag_name = dropdown.evaluate("el => el.tagName")
    except Exception:
        tag_name = None

    if tag_name and tag_name.lower() == "select":
        dropdown.select_option(label=size_value)
        return True

    dropdown.click()
    option = page.get_by_role("option", name=size_value)
    if option.count() == 0:
        option = page.get_by_text(size_value, exact=True)
    option.first.click()
    return True


def _set_sort_value(page, sort_value: str) -> str | None:
    dropdown = page.locator("select#sort-list")
    if dropdown.count() == 0:
        return None
    dropdown.first.wait_for(state="attached", timeout=10000)
    try:
        dropdown.first.scroll_into_view_if_needed()
    except Exception:
        pass
    if not sort_value:
        return None
    try:
        dropdown.first.evaluate(
            """(el, value) => {
                const option = Array.from(el.options || []).find(
                    o => (o.textContent || '').trim() === value || o.value === value
                );
                if (option) {
                    el.value = option.value;
                } else {
                    el.value = value;
                }
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
            }""",
            sort_value,
        )
    except Exception:
        return None
    # Read current selected value after the change.
    try:
        return dropdown.first.evaluate(
            """(el) => {
                const option = el.options[el.selectedIndex];
                return option ? option.textContent.trim() : "";
            }"""
        )
    except Exception:
        return None


def run_search(
    *,
    url: str,
    query: str | None,
    browse_path: str | None = None,
    store: str,
    search_type: str,
    apply_filters: bool,
    sort_value: str,
    size_value: str,
    keep_open: bool = False,
    headless: bool = True,
    slow_mo: int = 0,
) -> SearchResult:
    day_dir = _artifacts_day_dir()
    day_dir.mkdir(parents=True, exist_ok=True)
    run_dir = _artifacts_run_dir(day_dir, store, search_type, apply_filters)
    run_dir.mkdir(parents=True, exist_ok=True)
    default_sort = "Most Relevant" if search_type == "Search" else "Featured"
    normalized_sort = (sort_value or "").strip()
    needs_sort = bool(normalized_sort) and normalized_sort != default_sort

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            slow_mo=slow_mo,
            args=[
                "--start-maximized",
                "--auto-open-devtools-for-tabs",
            ],
        )
        context = browser.new_context(viewport=None, no_viewport=True)
        page = context.new_page()
        captured_payloads: list[dict] = []
        seen_requests: set[tuple[str, str, str | None]] = set()
        capture_enabled = False

        def handle_request(request):
            if not capture_enabled:
                return
            if "ml/v1/events" not in request.url:
                return
            if request.resource_type != "fetch":
                return
            signature = (request.url, request.method, request.post_data)
            if signature in seen_requests:
                return
            seen_requests.add(signature)
            payload = _extract_request_payload(request)
            captured_payloads.append(payload)

        page.on("request", handle_request)
        needs_size = bool(size_value and size_value != "48")
        page.goto(url, wait_until="domcontentloaded")
        if browse_path:
            page.wait_for_timeout(7000)
            base_url = url.replace("/homr", "", 1) if "/homr" in url else url
            if base_url.endswith("/") or browse_path.startswith("/"):
                target_browse_url = f"{base_url}{browse_path}"
            else:
                target_browse_url = f"{base_url}/{browse_path}"
            page.goto(
                target_browse_url,
                wait_until="commit" if apply_filters else "domcontentloaded",
            )
            # Browse: zoom + start capture immediately after navigation trigger.
            page.evaluate("document.documentElement.style.zoom = '0.7';")
            if not needs_sort and not needs_size:
                capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False
        if query:
            page.wait_for_timeout(7000)
            search_box = _find_search_box(page)
            if search_box is None:
                browser.close()
                raise RuntimeError("No se encontro la caja de busqueda en la pagina.")

            search_box.fill(query)
            search_box.press("Enter")
            # Search: zoom + capture immediately after search trigger.
            page.evaluate("document.documentElement.style.zoom = '0.7';")
            if not needs_sort and not needs_size:
                capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False

        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except PlaywrightTimeoutError:
            pass

        if needs_sort:
            _set_sort_value(page, normalized_sort)

        filters_to_apply: dict[str, list[str]] | None = None
        if apply_filters:
            filters_to_apply = show_filters_modal([])

        if needs_sort or needs_size or apply_filters:
            if needs_size:
                _apply_size_if_needed(page, size_value=size_value)
            if apply_filters and filters_to_apply:
                _apply_filters(page, filters_to_apply)
            captured_payloads.clear()
            # Capture immediately after the last parameter is applied (no load wait).
            capture_enabled = True
            page.wait_for_timeout(15000)
            capture_enabled = False

        if keep_open:
            try:
                page.wait_for_event("close")
            except PlaywrightTimeoutError:
                pass
        browser.close()

    payload_paths: list[str] = []
    if not captured_payloads:
        marker = run_dir / "NO_API_CALLS_FOUND.txt"
        marker.write_text("No ml/v1/events fetch requests were captured.\n", encoding="utf-8")
        return SearchResult(payload_paths=payload_paths)

    for index, payload in enumerate(captured_payloads, start=1):
        event_type = None
        if isinstance(payload, dict):
            payload_data = payload.get("payload")
            if isinstance(payload_data, dict):
                event_type = payload_data.get("type")
        payload_file = _payload_file_path(run_dir, index, event_type)
        payload_file.write_text(
            json.dumps(payload, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        payload_paths.append(str(payload_file))

    return SearchResult(payload_paths=payload_paths)
