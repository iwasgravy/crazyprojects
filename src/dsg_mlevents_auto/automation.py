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




def _apply_filters(page, filter_preview: list[dict], selections: dict[str, list[str]]) -> bool:
    if not selections or not filter_preview:
        return False
    applied = False
    root_selector = (
        "#plp-srlp-content-wrapper > div > "
        "div.plp-srlp-filters.hmf-display-none.hmf-display-lg-block.hmf-col.hmf-px-0"
    )
    root = page.locator(root_selector)
    if root.count() == 0:
        return False

    headers = root.locator(
        "button[aria-controls], button[aria-expanded], [role='button'][aria-controls], [role='button'][aria-expanded]"
    )

    def _is_selected(option_locator) -> bool:
        try:
            return option_locator.evaluate(
                """(el) => {
                    const input = el.shadowRoot?.querySelector('input[type="checkbox"], input[type="radio"]')
                        || el.querySelector('input[type="checkbox"], input[type="radio"]');
                    if (input) return !!input.checked;
                    const aria = el.getAttribute('aria-checked');
                    if (aria === 'true') return true;
                    const cls = (el.className || '').toString();
                    return /selected|checked|active/i.test(cls);
                }"""
            )
        except Exception:
            return False

    def _is_selected_shop_by_category(value_text: str) -> bool:
        try:
            chip_container = page.locator(
                "#plp-grid > div.filter-chip-slider-container.hmf-display-none.hmf-display-lg-flex."
                "hmf-justify-content-between.hmf-flex-nowrap.hmf-pl-s.hmf-mb-s.hmf-mt-m > div"
            )
            if chip_container.count() == 0:
                return False
            chip = chip_container.get_by_text(value_text, exact=True)
            return chip.count() > 0
        except Exception:
            return False

    def _click_option(option_locator) -> None:
        try:
            option_locator.click()
            return
        except Exception:
            pass
        try:
            option_locator.evaluate(
                """(el) => {
                    const root = el.shadowRoot || el;
                    const target =
                        root.querySelector('input[type="checkbox"], input[type="radio"]') ||
                        root.querySelector('label') ||
                        root.querySelector('button') ||
                        root.querySelector('a') ||
                        root.querySelector('span, div') ||
                        el;
                    target.click();
                    if (target.dispatchEvent) {
                        target.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                }"""
            )
        except Exception:
            pass

    for facet_name, values in selections.items():
        if not values:
            continue
        header = headers.filter(has_text=facet_name).first
        if header.count() == 0:
            header = root.get_by_text(facet_name, exact=True).first
        if header.count() == 0:
            continue
        panel_id = header.get_attribute("aria-controls")
        panel = page.locator(f"#{panel_id}") if panel_id else None
        if panel is None or panel.count() == 0:
            try:
                panel = header.locator("xpath=ancestor::div[1]/following-sibling::*[1]")
            except Exception:
                panel = None

        for value_text in values:
            option = None
            if panel is not None and panel.count() > 0:
                option = panel.locator("plp-components-filter-option").filter(has_text=value_text).first
                if option.count() == 0:
                    option = panel.get_by_text(value_text, exact=False).first
            if option is None or option.count() == 0:
                option = root.locator("plp-components-filter-option").filter(has_text=value_text).first

            if option is None or option.count() == 0:
                continue

            print(f"[filters-ui] selecting {facet_name} -> {value_text}")
            try:
                option.scroll_into_view_if_needed()
            except Exception:
                pass
            _click_option(option)
            if facet_name == "Shop by Category":
                selected_now = _is_selected_shop_by_category(value_text)
            else:
                selected_now = _is_selected(option)
            print(f"[filters-ui] selected={selected_now} {facet_name} -> {value_text}")
            if not selected_now:
                try:
                    container = option.locator("xpath=ancestor::label[1]").first
                    if container.count() == 0:
                        container = option.locator("xpath=ancestor::*[self::div or self::button or self::a][1]").first
                    if container.count() > 0:
                        container.click()
                except Exception:
                    pass
                if facet_name == "Shop by Category":
                    selected_now = _is_selected_shop_by_category(value_text)
                else:
                    selected_now = _is_selected(option)
                print(f"[filters-ui] retry selected={selected_now} {facet_name} -> {value_text}")
            if selected_now:
                applied = True
            # Wait for filters/results to refresh before applying the next option.
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass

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


def _extract_filter_headers(page) -> list[str]:
    headers: list[str] = []
    try:
        headers = page.evaluate(
            """() => {
                const normalize = (text) => text.replace(/\\s+/g, ' ').trim();
                const root = document.querySelector(
                    '#plp-srlp-content-wrapper > div > div.plp-srlp-filters.hmf-display-none.hmf-display-lg-block.hmf-col.hmf-px-0'
                );
                if (!root) return [];
                const seen = new Set();
                const results = [];
                const isLikelyHeader = (el) => {
                    if (!el) return false;
                    if (el.getAttribute('aria-controls')) return true;
                    if (el.getAttribute('aria-expanded') !== null) return true;
                    const className = (el.className || '').toString();
                    if (/accordion/i.test(className)) return true;
                    return false;
                };
                root.querySelectorAll('button, [role="button"], h2, h3, h4, summary').forEach((el) => {
                    const text = normalize(el.textContent || '');
                    if (!text) return;
                    if (!isLikelyHeader(el)) return;
                    if (seen.has(text)) return;
                    seen.add(text);
                    results.push(text);
                });
                return results;
            }"""
        )
    except Exception:
        headers = []
    return headers


def _expand_all_filter_accordions(page) -> None:
    try:
        page.evaluate(
            """() => {
                const root = document.querySelector(
                    '#plp-srlp-content-wrapper > div > div.plp-srlp-filters.hmf-display-none.hmf-display-lg-block.hmf-col.hmf-px-0'
                );
                if (!root) return;
                const candidates = root.querySelectorAll('button, [role="button"], summary');
                candidates.forEach((el) => {
                    const expanded = el.getAttribute('aria-expanded');
                    if (expanded === 'false') {
                        el.click();
                    }
                });
            }"""
        )
    except Exception:
        return


def _extract_filter_preview(page) -> list[dict]:
    try:
        return page.evaluate(
            """() => {
                const normalize = (text) => text.replace(/\\s+/g, ' ').trim();
                const splitLabelCount = (text) => {
                    const match = text.match(/^(.*?)(?:\\s*\\(([^)]*)\\))?$/);
                    if (!match) return { value: text, count: null };
                    const value = (match[1] || '').trim();
                    const countRaw = (match[2] || '').trim();
                    const count = countRaw ? countRaw : null;
                    return { value, count };
                };
                const root = document.querySelector(
                    '#plp-srlp-content-wrapper > div > div.plp-srlp-filters.hmf-display-none.hmf-display-lg-block.hmf-col.hmf-px-0'
                );
                if (!root) return [];
                const headers = Array.from(
                    root.querySelectorAll('button[aria-controls], button[aria-expanded], [role="button"][aria-controls], [role="button"][aria-expanded]')
                );
                const results = [];
                const optionSelectors = [
                    '#filter-wrapper > div.checkbox-container.hmf-position-relative.hmf-pr-xxs.view-more.ng-star-inserted > plp-components-filter-option',
                    'plp-components-filter-option',
                    '[data-testid*="filter-option" i]',
                    '.checkbox-container label',
                    '.checkbox-container button',
                    '.checkbox-container span',
                ];
                const blocked = new Set(['View All', 'View All Brands +', 'View More']);

                const collectOptions = (container, headerText) => {
                    if (!container) return [];
                    const options = [];
                    const seen = new Set();
                    for (const selector of optionSelectors) {
                        const candidates = container.querySelectorAll(selector);
                        for (const el of candidates) {
                            const text = normalize(el.textContent || '');
                            if (!text) continue;
                            if (text === headerText) continue;
                            if (blocked.has(text)) continue;
                            const parsed = splitLabelCount(text);
                            const key = parsed.value || text;
                            if (seen.has(key)) continue;
                            seen.add(key);
                            options.push({ value: parsed.value || text, count: parsed.count });
                            if (options.length >= 3) return options;
                        }
                    }
                    return options;
                };

                for (const header of headers) {
                    const name = normalize(header.textContent || '');
                    if (!name) continue;
                    const panelId = header.getAttribute('aria-controls');
                    let panel = panelId ? document.getElementById(panelId) : null;
                    if (!panel) {
                        const parent = header.closest('div');
                        panel = parent ? parent.nextElementSibling : null;
                    }
                    let options = collectOptions(panel, name);
                    if (!options.length) {
                        const headerParent = header.closest('div');
                        options = collectOptions(headerParent, name);
                    }
                    results.push({ name, values: options });
                }
                return results;
            }"""
        )
    except Exception:
        return []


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
        page.on(
            "console",
            lambda msg: print(f"[browser] {msg.type}: {msg.text}")
            if msg.text.startswith("[filters-ui]")
            else None,
        )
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
            filter_preview: list[dict] = []
            if search_type in {"Search", "Browse"}:
                _expand_all_filter_accordions(page)
                filter_preview = _extract_filter_preview(page)
                # Filters DOM snapshot and header txt disabled.
            filters_to_apply = show_filters_modal(filter_preview)
            print(f"[modal filtros] apply_filters={apply_filters} selections={filters_to_apply}")
            if filters_to_apply is None:
                browser.close()
                return SearchResult(payload_paths=[])

        if needs_sort or needs_size or apply_filters:
            if needs_size:
                _apply_size_if_needed(page, size_value=size_value)
            if apply_filters and filters_to_apply:
                _apply_filters(page, filter_preview, filters_to_apply)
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
