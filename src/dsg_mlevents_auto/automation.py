from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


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


def _apply_sort_if_needed(page, sort_value: str, default_sort: str) -> bool:
    if not sort_value or sort_value == default_sort:
        return False

    dropdown = page.locator("select#sort-list")
    if dropdown.count() == 0:
        return False

    dropdown.first.wait_for(state="visible", timeout=5000)
    dropdown.first.scroll_into_view_if_needed()
    dropdown.first.click()

    # Try label, then value, then text-contains via JS.
    attempts = [
        ("label", sort_value),
        ("value", sort_value),
    ]
    for kind, val in attempts:
        try:
            selected = dropdown.first.select_option(**{kind: val})
            if selected:
                page.wait_for_timeout(300)
                return True
        except Exception:
            pass

    try:
        matched = dropdown.first.evaluate(
            """(el, target) => {
                const norm = s => (s || "").trim().toLowerCase();
                const t = norm(target);
                const option = Array.from(el.options || []).find(
                    o => norm(o.textContent) === t || norm(o.textContent).includes(t)
                );
                if (!option) return false;
                el.value = option.value;
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('input', { bubbles: true }));
                return true;
            }""",
            sort_value,
        )
        if matched:
            page.wait_for_timeout(300)
            return True
    except Exception:
        pass

    return False


def _apply_view_if_needed(page, view_value: str, default_view: str = "48") -> bool:
    if not view_value or view_value == default_view:
        return False

    view_locators = [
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
        dropdown.select_option(label=view_value)
        return True

    dropdown.click()
    option = page.get_by_role("option", name=view_value)
    if option.count() == 0:
        option = page.get_by_text(view_value, exact=True)
    option.first.click()
    return True


def run_search(
    *,
    url: str,
    query: str | None,
    browse_path: str | None = None,
    store: str,
    search_type: str,
    apply_filters: bool,
    sort_value: str,
    default_sort: str,
    view_value: str,
    keep_open: bool = False,
    headless: bool = True,
    slow_mo: int = 0,
) -> SearchResult:
    day_dir = _artifacts_day_dir()
    day_dir.mkdir(parents=True, exist_ok=True)
    run_dir = _artifacts_run_dir(day_dir, store, search_type, apply_filters)
    run_dir.mkdir(parents=True, exist_ok=True)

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
            captured_payloads.append(_extract_request_payload(request))

        page.on("request", handle_request)
        page.goto(url, wait_until="domcontentloaded")
        if browse_path:
            page.wait_for_timeout(7000)
            base_url = url.replace("/homr", "", 1) if "/homr" in url else url
            if base_url.endswith("/") or browse_path.startswith("/"):
                target_browse_url = f"{base_url}{browse_path}"
            else:
                target_browse_url = f"{base_url}/{browse_path}"
            page.goto(target_browse_url, wait_until="domcontentloaded")
            # Browse: zoom + start capture immediately after navigation trigger.
            page.evaluate("document.documentElement.style.zoom = '0.7';")
            capture_enabled = True
            page.wait_for_timeout(15000)
            capture_enabled = False
        if query:
            page.wait_for_timeout(7000)
            search_box = _find_search_box(page)
            if search_box is None:
                browser.close()
                raise RuntimeError("No se encontro la caja de busqueda en la pagina.")

            # Start capture right before triggering the search.
            capture_enabled = True
            search_box.fill(query)
            search_box.press("Enter")
            # Search: zoom + capture immediately after search trigger.
            page.evaluate("document.documentElement.style.zoom = '0.7';")

        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except PlaywrightTimeoutError:
            pass

        needs_sort = bool(sort_value and sort_value != default_sort)
        needs_view = bool(view_value and view_value != "48")

        # If Search was used, capture already started at the trigger; keep it open for 15s.
        if query:
            page.wait_for_timeout(15000)
            capture_enabled = False
        else:
            # IMPORTANT: Browse capture happens after navigation (handled above).
            if not needs_sort and not needs_view:
                if not capture_enabled:
                    capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False
            else:
                _apply_sort_if_needed(page, sort_value=sort_value, default_sort=default_sort)
                _apply_view_if_needed(page, view_value=view_value)
                captured_payloads.clear()
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except PlaywrightTimeoutError:
                    pass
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
