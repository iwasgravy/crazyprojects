from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .ui import show_filters_modal


@dataclass(frozen=True)
class SearchResult:
    payload_paths: list[str]

KNOWN_EVENT_TYPES = {"S", "C", "PCL", "SPL", "I", "SPCL"}
SUMMARY_EVENT_ORDER = ["S", "C", "PCL", "SPL", "I", "SPCL"]

SEARCH_SORT_OPTIONS = [
    "Most Relevant",
    "Top Sellers",
    "Savings High to Low",
    "Price Low to High",
    "Price High to Low",
    "New Products",
    "Brand (A-Z)",
]

BROWSE_SORT_OPTIONS = [
    "Top Sellers",
    "Savings High to Low",
    "Price Low to High",
    "Price High to Low",
    "New Products",
    "Brand (A-Z)",
    "Featured",
]


@dataclass
class ValidationContext:
    store: str
    date_str: str
    apply_filters: bool = False
    view_size: int | None = None
    view_size_ui: int | None = None
    filter_header_count: int | None = None
    filter_headers_ui: list[str] | None = None
    selected_filter_header_count: int | None = None
    total_products_ui: int | None = None
    total_products_ui_sp: int | None = None
    total_products_ui_pcs: int | None = None
    total_products_ui_pagination: int | None = None
    search_mode: str | None = None
    search_type: str | None = None
    sort_value_expected: str | None = None
    sort_index_ui: int | None = None
    navigate_to_page: int = 1
    items_expected: int | None = None
    items_actual: int | None = None
    facets_expected: int | None = None
    facets_actual: int | None = None
    items_per_row_ui: int | None = None
    is_last_i_event: bool = False
    last_event_id: str | None = None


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


def _payload_file_path(day_dir: Path, index: int, event_type: str | None, result_tag: str | None) -> Path:
    timestamp = datetime.now().strftime("%H%M%S")
    suffix = _sanitize_type(event_type)
    if result_tag:
        suffix = f"{suffix}-{result_tag}"
    return day_dir / f"mlv1-events-{timestamp}-{index:03d}-{suffix}.json"

def _insert_error_field(payload_data: dict, key: str) -> None:
    error_key = f"{key}_ERROR"
    if error_key in payload_data:
        payload_data[error_key] = "ERROR"
        return
    if key not in payload_data:
        payload_data[key] = None
    new_data: dict = {}
    inserted = False
    for k, v in payload_data.items():
        new_data[k] = v
        if k == key and not inserted:
            new_data[error_key] = "ERROR"
            inserted = True
    if not inserted:
        new_data[error_key] = "ERROR"
    payload_data.clear()
    payload_data.update(new_data)


def _mark_error(target: dict, key: str, expected: str) -> None:
    if key not in target:
        target[key] = None
    _insert_error_field(target, key)


def _expected_sort_index(search_type: str | None, sort_label: str | None) -> int | None:
    if not isinstance(sort_label, str) or not sort_label.strip():
        return None
    options = BROWSE_SORT_OPTIONS if search_type == "Browse" else SEARCH_SORT_OPTIONS
    normalized = " ".join(sort_label.split()).lower()
    for idx, option in enumerate(options):
        if " ".join(option.split()).lower() == normalized:
            return idx
    return None


def _extract_sort_index_ui(page) -> int | None:
    try:
        selected_index = page.evaluate(
            """() => {
                const select = document.querySelector("select#sort-list");
                if (!select) return null;
                const idx = Number(select.selectedIndex);
                return Number.isFinite(idx) && idx >= 0 ? idx : null;
            }"""
        )
    except Exception:
        return None
    return selected_index if isinstance(selected_index, int) else None


def _extract_view_size_ui(page) -> int | None:
    try:
        selected_size = page.evaluate(
            """() => {
                const parseSize = (value) => {
                    if (value == null) return null;
                    const match = String(value).trim().match(/\\b(48|96|144)\\b/);
                    if (!match) return null;
                    const parsed = Number(match[1]);
                    return Number.isFinite(parsed) ? parsed : null;
                };

                const topPagination = document.querySelector(
                    "#plp-srlp-top-pagination > div.top-pagination.hmf-display-none.hmf-display-lg-block"
                );
                if (topPagination) {
                    const candidates = Array.from(
                        topPagination.querySelectorAll("button, a, [role='button'], li, span, div")
                    );
                    const buttonCandidates = candidates
                        .map((el) => {
                            const label = (el.textContent || "").replace(/\\s+/g, " ").trim();
                            const size = parseSize(label);
                            if (!size) return null;
                            const cls = (el.className || "").toString().toLowerCase();
                            const ariaPressed = (el.getAttribute("aria-pressed") || "").toLowerCase();
                            const ariaCurrent = (el.getAttribute("aria-current") || "").toLowerCase();
                            const ariaSelected = (el.getAttribute("aria-selected") || "").toLowerCase();
                            const dataActive = (el.getAttribute("data-active") || "").toLowerCase();
                            const isActive =
                                ariaPressed === "true" ||
                                ariaCurrent === "true" ||
                                ariaCurrent === "page" ||
                                ariaSelected === "true" ||
                                dataActive === "true" ||
                                /(^|\\s)(active|selected|is-active|current)(\\s|$)/.test(cls);
                            return { size, isActive };
                        })
                        .filter(Boolean);

                    const active = buttonCandidates.find((x) => x.isActive);
                    if (active) return active.size;
                    if (buttonCandidates.length === 1) return buttonCandidates[0].size;
                }

                const select =
                    document.querySelector("select[name*='view' i]") ||
                    document.querySelector("select[id*='view' i]") ||
                    document.querySelector("[data-testid*='view' i] select") ||
                    document.querySelector("select[data-testid*='view' i]");
                if (!select) return null;
                const option = select.options && select.selectedIndex >= 0 ? select.options[select.selectedIndex] : null;
                const raw = option ? ((option.value || option.textContent || '').trim()) : ((select.value || '').trim());
                return parseSize(raw);
            }"""
        )
    except Exception:
        return None
    return selected_size if isinstance(selected_size, int) else None


def _validate_global_fields(payload_data: dict, ctx: ValidationContext, event_type: str) -> tuple[list[str], int]:
    errors: list[str] = []
    checks = 0

    channel = payload_data.get("channel")
    checks += 1
    if channel != "web":
        errors.append(f"channel expected web, got {channel}")
        _mark_error(payload_data, "channel", "web")

    date_value = payload_data.get("date")
    checks += 1
    if date_value != ctx.date_str:
        errors.append(f"date expected {ctx.date_str}, got {date_value}")
        _mark_error(payload_data, "date", ctx.date_str)

    store_value = payload_data.get("store")
    checks += 1
    if store_value != ctx.store:
        errors.append(f"store expected {ctx.store}, got {store_value}")
        _mark_error(payload_data, "store", ctx.store)

    expected_search_type = "PLP" if ctx.search_type == "Browse" else "SRLP"
    checks += 1
    search_data = payload_data.get("search")
    if not isinstance(search_data, dict):
        errors.append(f"search.type expected {expected_search_type}, got null")
        payload_data["search"] = {}
        search_data = payload_data["search"]
        _mark_error(search_data, "type", expected_search_type)
    else:
        search_type_value = search_data.get("type")
        if search_type_value != expected_search_type:
            errors.append(f"search.type expected {expected_search_type}, got {search_type_value}")
            _mark_error(search_data, "type", expected_search_type)

    if ctx.search_type == "Browse":
        checks += 1
        if search_data.get("category") is None:
            errors.append("search.category expected non-null (Browse), got null")
            _mark_error(search_data, "category", "non-null")

    expected_page = max(0, int(ctx.navigate_to_page) - 1)
    checks += 1
    page_value = search_data.get("page")
    if page_value != expected_page:
        errors.append(f"search.page expected {expected_page}, got {page_value}")
        _mark_error(search_data, "page", str(expected_page))

    checks += 1
    size_value = search_data.get("size")
    expected_view_size = ctx.view_size_ui if isinstance(ctx.view_size_ui, int) else None
    if expected_view_size is None:
        errors.append("search.size expected UI View selected value (48/96/144), got unavailable")
        _mark_error(search_data, "size", "UI View selected value (48/96/144)")
    else:
        size_ok = False
        if isinstance(size_value, int):
            size_ok = size_value == expected_view_size
        elif isinstance(size_value, str):
            size_ok = size_value.strip() == str(expected_view_size)
        if not size_ok:
            errors.append(f"search.size expected {expected_view_size} (UI View), got {size_value}")
            _mark_error(search_data, "size", str(expected_view_size))

    checks += 1
    sort_value = search_data.get("sort")
    expected_sort_idx = ctx.sort_index_ui if isinstance(ctx.sort_index_ui, int) else None
    if expected_sort_idx is None:
        errors.append("search.sort expected UI dropdown selectedIndex, got unavailable")
        _mark_error(search_data, "sort", "UI dropdown selectedIndex")
    else:
        actual_sort_idx: int | None = None
        if isinstance(sort_value, int):
            actual_sort_idx = sort_value
        elif isinstance(sort_value, str) and sort_value.strip().isdigit():
            actual_sort_idx = int(sort_value.strip())
        if actual_sort_idx != expected_sort_idx:
            errors.append(f"search.sort expected {expected_sort_idx} (UI dropdown), got {sort_value}")
            _mark_error(search_data, "sort", str(expected_sort_idx))

    if event_type != "I" and ctx.apply_filters and isinstance(ctx.selected_filter_header_count, int):
        checks += 1
        filters_value = search_data.get("filters")
        if not isinstance(filters_value, list):
            errors.append(f"search.filters expected list (Apply filters), got {type(filters_value).__name__}")
            _mark_error(search_data, "filters", f"{ctx.selected_filter_header_count} selected filters")
        else:
            checks += 1
            selected_filters_json_count = len(filters_value)
            if selected_filters_json_count != ctx.selected_filter_header_count:
                errors.append(
                    "search.filters expected "
                    f"{ctx.selected_filter_header_count} selected filters, got {selected_filters_json_count}"
                )
                _mark_error(search_data, "filters", f"{ctx.selected_filter_header_count} selected filters")

    if event_type != "S":
        expected_parent_id = ctx.last_event_id
        checks += 1
        parent_id = payload_data.get("parentId")
        if not isinstance(expected_parent_id, str) or not expected_parent_id:
            errors.append("parentId expected previous S id, but S id is unavailable")
            _mark_error(payload_data, "parentId", "S.id")
        elif parent_id != expected_parent_id:
            errors.append(f"parentId expected {expected_parent_id}, got {parent_id}")
            _mark_error(payload_data, "parentId", expected_parent_id)

    result_data = payload_data.get("result")
    if not isinstance(result_data, dict):
        payload_data["result"] = {}
        result_data = payload_data["result"]

    expected_total: int | None = None
    if event_type != "I" and isinstance(ctx.total_products_ui_pagination, int):
        expected_total = ctx.total_products_ui_pagination

    if event_type != "I" and isinstance(expected_total, int):
        checks += 1
        total_value = result_data.get("total")
        if not isinstance(total_value, int):
            errors.append(f"result.total expected int, got {type(total_value).__name__}")
            _mark_error(result_data, "total", "int")
        elif total_value != expected_total:
            errors.append(f"result.total expected {expected_total} (UI Top Pagination), got {total_value}")
            _mark_error(result_data, "total", str(expected_total))

    result_type = result_data.get("type")
    if ctx.search_mode == "Normal":
        checks += 1
        if result_type != "NRM":
            errors.append(f"result.type expected NRM (Normal), got {result_type}")
            _mark_error(result_data, "type", "NRM")
    elif ctx.search_type == "Browse":
        checks += 1
        if result_type is not None:
            errors.append(f"result.type expected null (Browse), got {result_type}")
            _mark_error(result_data, "type", "null")

    if event_type != "I" and isinstance(ctx.filter_header_count, int):
        facets_value = result_data.get("facets")
        if not isinstance(facets_value, list):
            checks += 1
            errors.append(f"result.facets expected list, got {type(facets_value).__name__}")
            _mark_error(result_data, "facets", "list")
        else:
            json_count = len(facets_value)
            facets_adjustment = 2 if ctx.search_type == "Browse" else 1
            json_adjusted = max(0, json_count - facets_adjustment)
            ctx.facets_expected = json_adjusted
            ctx.facets_actual = json_count
            checks += 1
            if ctx.filter_header_count != json_adjusted:
                errors.append(
                    f"result.facets expected {ctx.filter_header_count} headers, got {json_adjusted} (json-adjusted)"
                )
                _mark_error(result_data, "facets", f"{ctx.filter_header_count} headers")

    return errors, checks


def _validate_event_S(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    errors: list[str] = []
    checks = 0
    payload_data = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(payload_data, dict):
        errors.append("payload.payload missing or not a dict")
        if isinstance(payload, dict):
            payload["payload"] = {}
            payload_data = payload["payload"]
        else:
            return errors, checks

    event_id = payload_data.get("id")
    checks += 1
    if isinstance(event_id, str) and event_id:
        ctx.last_event_id = event_id
    else:
        errors.append("id missing")
        _mark_error(payload_data, "id", "non-empty string")

    result_data = payload_data.get("result")
    if isinstance(result_data, dict) and isinstance(ctx.view_size, int):
        items_value = result_data.get("items")
        if not isinstance(items_value, (list, dict)):
            checks += 1
            errors.append(f"result.items expected list, got {type(items_value).__name__}")
            _mark_error(result_data, "items", "list")
        if isinstance(items_value, list):
            ctx.items_actual = len(items_value)
            if isinstance(ctx.total_products_ui, int):
                checks += 1
                if ctx.items_actual != ctx.total_products_ui:
                    errors.append(
                        f"result.items expected {ctx.total_products_ui} (Conteo items S UI), got {ctx.items_actual}"
                    )
                    _mark_error(result_data, "items", str(ctx.total_products_ui))
        elif isinstance(items_value, dict):
            ctx.items_actual = 1
            if isinstance(ctx.total_products_ui, int):
                checks += 1
                if ctx.items_actual != ctx.total_products_ui:
                    errors.append(
                        f"result.items expected {ctx.total_products_ui} (Conteo items S UI), got {ctx.items_actual}"
                    )
                    _mark_error(result_data, "items", str(ctx.total_products_ui))

    return errors, checks


def _validate_event_C(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    return [], 0


def _validate_event_PCL(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    errors: list[str] = []
    checks = 0
    payload_data = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(payload_data, dict):
        errors.append("payload.payload missing or not a dict")
        if isinstance(payload, dict):
            payload["payload"] = {}
            payload_data = payload["payload"]
        else:
            return errors, checks

    expected_pcs = ctx.total_products_ui_pcs
    if not isinstance(expected_pcs, int):
        return errors, checks

    checks += 1
    result_data = payload_data.get("result")
    if not isinstance(result_data, dict):
        errors.append("result.items expected list, got null")
        payload_data["result"] = {}
        _mark_error(payload_data["result"], "items", str(expected_pcs))
        return errors, checks

    checks += 1
    items_value = result_data.get("items")
    if isinstance(items_value, list):
        items_count = len(items_value)
    elif isinstance(items_value, dict):
        items_count = 1
    else:
        errors.append(f"result.items expected list, got {type(items_value).__name__}")
        _mark_error(result_data, "items", str(expected_pcs))
        return errors, checks

    checks += 1
    if items_count != expected_pcs:
        errors.append(f"result.items expected {expected_pcs} (UI PCS), got {items_count}")
        _mark_error(result_data, "items", str(expected_pcs))

    return errors, checks


def _validate_event_SPL(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    errors: list[str] = []
    checks = 0
    payload_data = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(payload_data, dict):
        errors.append("payload.payload missing or not a dict")
        if isinstance(payload, dict):
            payload["payload"] = {}
            payload_data = payload["payload"]
        else:
            return errors, checks

    expected_sp = ctx.total_products_ui_sp
    checks += 1
    if not isinstance(expected_sp, int):
        errors.append("result.items expected UI SP count, got unavailable")
        result_data = payload_data.get("result")
        if not isinstance(result_data, dict):
            payload_data["result"] = {}
            result_data = payload_data["result"]
        _mark_error(result_data, "items", "UI SP count")
        return errors, checks

    checks += 1
    result_data = payload_data.get("result")
    if not isinstance(result_data, dict):
        errors.append("result.items expected int/list, got null")
        payload_data["result"] = {}
        _mark_error(payload_data["result"], "items", str(expected_sp))
        return errors, checks

    checks += 1
    items_value = result_data.get("items")
    actual_items: int | None = None
    if isinstance(items_value, int):
        actual_items = items_value
    elif isinstance(items_value, str) and items_value.strip().isdigit():
        actual_items = int(items_value.strip())
    elif isinstance(items_value, list):
        actual_items = len(items_value)
    elif isinstance(items_value, dict):
        actual_items = 1
    else:
        errors.append(f"result.items expected int/list, got {type(items_value).__name__}")
        _mark_error(result_data, "items", str(expected_sp))
        return errors, checks

    checks += 1
    if actual_items != expected_sp:
        errors.append(f"result.items expected {expected_sp} (UI SP), got {actual_items}")
        _mark_error(result_data, "items", str(expected_sp))

    return errors, checks


def _validate_event_I(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    errors: list[str] = []
    checks = 0
    payload_data = payload.get("payload") if isinstance(payload, dict) else None
    if not isinstance(payload_data, dict):
        errors.append("payload.payload missing or not a dict")
        if isinstance(payload, dict):
            payload["payload"] = {}
            payload_data = payload["payload"]
        else:
            return errors, checks

    if ctx.apply_filters and isinstance(ctx.selected_filter_header_count, int):
        checks += 1
        search_data = payload_data.get("search")
        if not isinstance(search_data, dict):
            errors.append("search.filters expected list (Apply filters), got null")
            payload_data["search"] = {}
            _mark_error(payload_data["search"], "filters", f"{ctx.selected_filter_header_count} selected filters")
        else:
            filters_value = search_data.get("filters")
            checks += 1
            if not isinstance(filters_value, list):
                errors.append(f"search.filters expected list (Apply filters), got {type(filters_value).__name__}")
                _mark_error(search_data, "filters", f"{ctx.selected_filter_header_count} selected filters")
            else:
                selected_filters_json_count = len(filters_value)
                if selected_filters_json_count != ctx.selected_filter_header_count:
                    errors.append(
                        "search.filters expected "
                        f"{ctx.selected_filter_header_count} selected filters, got {selected_filters_json_count}"
                    )
                    _mark_error(search_data, "filters", f"{ctx.selected_filter_header_count} selected filters")

        checks += 1
        result_data = payload_data.get("result")
        if not isinstance(result_data, dict):
            errors.append("result.facets expected list (Apply filters), got null")
            payload_data["result"] = {}
            _mark_error(payload_data["result"], "facets", f"{ctx.selected_filter_header_count} selected filters")
        else:
            facets_value = result_data.get("facets")
            checks += 1
            if not isinstance(facets_value, list):
                errors.append(f"result.facets expected list (Apply filters), got {type(facets_value).__name__}")
                _mark_error(result_data, "facets", f"{ctx.selected_filter_header_count} selected filters")
            else:
                selected_facets_json_count = len(facets_value)
                if selected_facets_json_count != ctx.selected_filter_header_count:
                    errors.append(
                        "result.facets expected "
                        f"{ctx.selected_filter_header_count} selected filters, got {selected_facets_json_count}"
                    )
                    _mark_error(result_data, "facets", f"{ctx.selected_filter_header_count} selected filters")

    if isinstance(ctx.items_per_row_ui, int) and ctx.is_last_i_event:
        checks += 1
        result_data = payload_data.get("result")
        if not isinstance(result_data, dict):
            errors.append("result.total expected int, got null")
            payload_data["result"] = {}
            _mark_error(payload_data["result"], "total", str(ctx.items_per_row_ui))
        else:
            total_value = result_data.get("total")
            if not isinstance(total_value, int):
                errors.append(f"result.total expected int, got {type(total_value).__name__}")
                _mark_error(result_data, "total", "int")
            elif total_value != ctx.items_per_row_ui:
                errors.append(
                    f"result.total expected {ctx.items_per_row_ui} (UI first row), got {total_value}"
                )
                _mark_error(result_data, "total", str(ctx.items_per_row_ui))

    if isinstance(ctx.items_per_row_ui, int) and ctx.is_last_i_event:
        checks += 1
        result_data = payload_data.get("result")
        if not isinstance(result_data, dict):
            errors.append("result.items expected list, got null")
            payload_data["result"] = {}
            _mark_error(payload_data["result"], "items", f"{ctx.items_per_row_ui} first-row items")
        else:
            items_value = result_data.get("items")
            if not isinstance(items_value, list):
                checks += 1
                errors.append(f"result.items expected list, got {type(items_value).__name__}")
                _mark_error(result_data, "items", f"{ctx.items_per_row_ui} first-row items")
            else:
                checks += 1
                items_count = len(items_value)
                if items_count != ctx.items_per_row_ui:
                    errors.append(
                        f"result.items expected {ctx.items_per_row_ui} (UI first row), got {items_count}"
                    )
                    _mark_error(result_data, "items", str(ctx.items_per_row_ui))

    return errors, checks


def _validate_event_SPCL(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    return [], 0


EVENT_VALIDATORS = {
    "S": _validate_event_S,
    "C": _validate_event_C,
    "PCL": _validate_event_PCL,
    "SPL": _validate_event_SPL,
    "I": _validate_event_I,
    "SPCL": _validate_event_SPCL,
}


PERSONAL_VALIDATION_LAST_EVENT_TYPES = {"S", "I", "PCL"}


def _validate_global_payload(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    if not isinstance(payload, dict):
        return ["payload is not a dict"], 0
    payload_data = payload.get("payload")
    if not isinstance(payload_data, dict):
        return ["payload.payload missing or not a dict"], 0
    event_type = payload_data.get("type")
    if not isinstance(event_type, str) or not event_type:
        return ["payload.payload.type missing"], 0
    return _validate_global_fields(payload_data, ctx, event_type)


def _validate_personal_payload(payload: dict, ctx: ValidationContext) -> tuple[list[str], int]:
    if not isinstance(payload, dict):
        return ["payload is not a dict"], 0
    payload_data = payload.get("payload")
    if not isinstance(payload_data, dict):
        return ["payload.payload missing or not a dict"], 0
    event_type = payload_data.get("type")
    if not event_type:
        return ["payload.payload.type missing"], 0
    validator = EVENT_VALIDATORS.get(event_type)
    if not validator:
        if event_type not in KNOWN_EVENT_TYPES:
            return [f"unknown payload.payload.type: {event_type}"], 0
        return [], 0
    return validator(payload, ctx)


def _print_validation_summary(validation_summary: dict[str, dict[str, int]]) -> None:
    print("Resumen de validaciones por type:")
    for event_type in SUMMARY_EVENT_ORDER:
        counts = validation_summary.get(event_type, {"total": 0, "ok": 0, "error": 0})
        print(f"- {event_type}: total={counts['total']} ok={counts['ok']} error={counts['error']}")
    extras = [k for k in validation_summary.keys() if k not in SUMMARY_EVENT_ORDER]
    for event_type in sorted(extras):
        counts = validation_summary[event_type]
        print(f"- {event_type}: total={counts['total']} ok={counts['ok']} error={counts['error']}")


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

    def _wait_for_filters_and_results_ready(timeout_ms: int = 20000) -> None:
        try:
            page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except Exception:
            pass
        try:
            root.first.wait_for(state="visible", timeout=timeout_ms)
        except Exception:
            pass
        try:
            headers.first.wait_for(state="attached", timeout=timeout_ms)
        except Exception:
            pass
        product_selectors = [
            "#plp-grid",
            "[data-testid*='product-grid' i]",
            "[data-testid*='product-card' i]",
            "plp-components-product-card",
            "[class*='product-card' i]",
        ]
        for selector in product_selectors:
            try:
                page.wait_for_selector(selector, state="visible", timeout=3000)
                break
            except Exception:
                continue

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

    ordered_selections: list[tuple[str, str]] = []
    for facet_name, values in selections.items():
        if not values:
            continue
        for value_text in values:
            ordered_selections.append((facet_name, value_text))

    total_selections = len(ordered_selections)
    print(f"[filters-ui] ordered selections: {ordered_selections}")
    for index, (facet_name, value_text) in enumerate(ordered_selections):
        print(f"[filters-ui] processing {index + 1}/{total_selections}: {facet_name} -> {value_text}", flush=True)
        try:
            root.first.wait_for(state="visible", timeout=20000)
        except Exception:
            pass
        headers = root.locator(
            "button[aria-controls], button[aria-expanded], [role='button'][aria-controls], [role='button'][aria-expanded]"
        )
        header = headers.filter(has_text=facet_name).first
        if header.count() == 0:
            header = root.get_by_text(facet_name, exact=True).first
        if header.count() == 0:
            print(f"[filters-ui] header not found for facet: {facet_name}")
            continue
        panel_id = header.get_attribute("aria-controls")
        panel = page.locator(f"#{panel_id}") if panel_id else None
        if panel is None or panel.count() == 0:
            try:
                panel = header.locator("xpath=ancestor::div[1]/following-sibling::*[1]")
            except Exception:
                panel = None

        option = None
        if panel is not None and panel.count() > 0:
            option = panel.locator("plp-components-filter-option").filter(has_text=value_text).first
            if option.count() == 0:
                option = panel.get_by_text(value_text, exact=False).first
        if option is None or option.count() == 0:
            option = root.locator("plp-components-filter-option").filter(has_text=value_text).first

        if option is None or option.count() == 0:
            print(f"[filters-ui] option not found for {facet_name} -> {value_text}")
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
        # Skip any wait after the last selection to start capturing immediately.
        if index < total_selections - 1:
            _wait_for_filters_and_results_ready()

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


def _parse_products_total_text(text: str | None) -> int | None:
    if not text:
        return None
    matches = re.findall(r"\d[\d,]*", text)
    if not matches:
        return None
    digits = matches[0].replace(",", "")
    try:
        return int(digits)
    except ValueError:
        return None


def _extract_products_total_ui(page) -> int | None:
    try:
        return page.evaluate(
            """() => {
                const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const itemRoots = (() => {
                    const container = document.querySelector('#plp-container');
                    if (container) {
                        const roots = Array.from(container.children || []).filter(
                            (el) => el && el.tagName && el.tagName.toLowerCase() === 'div'
                        );
                        if (roots.length > 0) return roots;
                    }
                    return Array.from(
                        document.querySelectorAll(
                            "#plp-grid [data-testid*='product-card' i], plp-components-product-card, [class*='product-card' i]"
                        )
                    );
                })();

                if (itemRoots.length === 0) return null;

                const hasSponsoredDiv = (root) => {
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            if (el.tagName && el.tagName.toLowerCase() === 'div') {
                                if (normalize(el.textContent || '') === 'sponsored') {
                                    return true;
                                }
                            }
                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return false;
                };

                let nonSponsoredCount = 0;
                for (const item of itemRoots) {
                    if (!hasSponsoredDiv(item)) nonSponsoredCount += 1;
                }
                return nonSponsoredCount;
            }"""
        )
    except Exception:
        return None


def _extract_items_per_row_ui(page) -> int | None:
    try:
        return page.evaluate(
            """() => {
                const selectors = [
                    "#plp-grid plp-components-product-card",
                    "plp-components-product-card",
                    "#plp-grid [data-testid*='product-card' i]",
                ];
                let candidates = [];
                for (const selector of selectors) {
                    const found = Array.from(document.querySelectorAll(selector));
                    if (found.length > 0) {
                        candidates = found;
                        break;
                    }
                }
                if (!candidates.length) return null;

                const visible = candidates.filter((el) => {
                    const rect = el.getBoundingClientRect();
                    if (!rect || rect.width <= 0 || rect.height <= 0) return false;
                    const style = window.getComputedStyle(el);
                    return style.display !== 'none' && style.visibility !== 'hidden';
                });
                if (!visible.length) return null;

                // Deduplicate by position to avoid counting nested card nodes as separate items.
                const byPos = new Map();
                for (const el of visible) {
                    const rect = el.getBoundingClientRect();
                    const key = `${Math.round(rect.top)}:${Math.round(rect.left)}`;
                    if (!byPos.has(key)) byPos.set(key, el);
                }
                const uniqueVisible = Array.from(byPos.values());
                if (!uniqueVisible.length) return null;

                const tops = uniqueVisible.map((el) => ({
                    top: Math.round(el.getBoundingClientRect().top),
                    left: Math.round(el.getBoundingClientRect().left),
                }));
                tops.sort((a, b) => (a.top - b.top) || (a.left - b.left));
                const firstTop = tops[0].top;
                const tolerance = 6;
                const firstRow = tops.filter((item) => Math.abs(item.top - firstTop) <= tolerance);
                return firstRow.length > 0 ? firstRow.length : null;
            }"""
        )
    except Exception:
        return None


def _extract_products_total_ui_sp(page) -> int | None:
    try:
        return page.evaluate(
            """() => {
                const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const itemRoots = (() => {
                    const container = document.querySelector('#plp-container');
                    if (container) {
                        const roots = Array.from(container.children || []).filter(
                            (el) => el && el.tagName && el.tagName.toLowerCase() === 'div'
                        );
                        if (roots.length > 0) return roots;
                    }
                    return Array.from(
                        document.querySelectorAll(
                            "#plp-grid [data-testid*='product-card' i], plp-components-product-card, [class*='product-card' i]"
                        )
                    );
                })();

                const hasSponsoredDiv = (root) => {
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            if (el.tagName && el.tagName.toLowerCase() === 'div') {
                                const text = normalize(el.textContent || '');
                                if (text === 'sponsored') {
                                    return true;
                                }
                            }
                            if (el.shadowRoot) {
                                stack.push(el.shadowRoot);
                            }
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) {
                                stack.push(children[i]);
                            }
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) {
                                stack.push(children[i]);
                            }
                        }
                    }
                    return false;
                };

                let sponsoredItems = 0;
                for (const item of itemRoots) {
                    if (hasSponsoredDiv(item)) {
                        sponsoredItems += 1;
                    }
                }
                return sponsoredItems;
            }"""
        )
    except Exception:
        return None


def _extract_products_total_ui_pcs(page) -> int | None:
    try:
        return page.evaluate(
            """() => {
                const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const itemRoots = (() => {
                    const container = document.querySelector('#plp-container');
                    if (container) {
                        const roots = Array.from(container.children || []).filter(
                            (el) =>
                                el &&
                                el.tagName &&
                                !['script', 'style', 'template'].includes(el.tagName.toLowerCase())
                        );
                        if (roots.length > 0) return roots;
                    }
                    return [];
                })();

                const hasProductCard = (root) => {
                    if (!root || !root.tagName) return false;
                    const rootTag = root.tagName.toLowerCase();
                    if (rootTag === 'plp-components-product-card') return true;
                    if (
                        (root.getAttribute && /product-card/i.test(root.getAttribute('data-testid') || '')) ||
                        (typeof root.className === 'string' && /product-card/i.test(root.className))
                    ) {
                        return true;
                    }
                    const card = root.querySelector(
                        "plp-components-product-card, [data-testid*='product-card' i], [class*='product-card' i]"
                    );
                    return Boolean(card);
                };

                const hasPinnedContentMarker = (root) => {
                    if (!root) return false;
                    if (root.id && /^pinned-content-/i.test(root.id)) return true;
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            if (el.id && /^pinned-content-/i.test(el.id)) return true;

                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return false;
                };

                const hasShopNowCta = (root) => {
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            const text = normalize(el.textContent || '');
                            const isCtaNode =
                                el.tagName === 'A' ||
                                el.tagName === 'BUTTON' ||
                                (el.getAttribute && el.getAttribute('role') === 'button');
                            if (isCtaNode && /(^|\\s)shop\\s+now(\\s|$)/i.test(text)) return true;
                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return false;
                };

                let pcsCount = 0;
                for (const item of itemRoots) {
                    if (hasPinnedContentMarker(item)) {
                        pcsCount += 1;
                        continue;
                    }
                    if (!hasProductCard(item) && hasShopNowCta(item)) pcsCount += 1;
                }
                return pcsCount;
            }"""
        )
    except Exception:
        return None


def _extract_products_ui_pcs_debug(page) -> list[str]:
    try:
        rows = page.evaluate(
            """() => {
                const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const container = document.querySelector('#plp-container');
                if (!container) return [];
                const roots = Array.from(container.children || []).filter(
                    (el) =>
                        el &&
                        el.tagName &&
                        !['script', 'style', 'template'].includes(el.tagName.toLowerCase())
                );

                const hasPinned = (root) => {
                    if (!root) return false;
                    if (root.id && /^pinned-content-/i.test(root.id)) return true;
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            if (el.id && /^pinned-content-/i.test(el.id)) return true;
                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return false;
                };

                const firstPinnedId = (root) => {
                    if (!root) return null;
                    if (root.id && /^pinned-content-/i.test(root.id)) return root.id;
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            if (el.id && /^pinned-content-/i.test(el.id)) return el.id;
                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return null;
                };

                const hasShopNowCta = (root) => {
                    const stack = [root];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            const el = node;
                            const text = normalize(el.textContent || '');
                            const isCtaNode =
                                el.tagName === 'A' ||
                                el.tagName === 'BUTTON' ||
                                (el.getAttribute && el.getAttribute('role') === 'button');
                            if (isCtaNode && /(^|\\s)shop\\s+now(\\s|$)/i.test(text)) return true;
                            if (el.shadowRoot) stack.push(el.shadowRoot);
                            const children = el.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }
                    return false;
                };

                const rows = [];
                for (let i = 0; i < roots.length; i += 1) {
                    const root = roots[i];
                    const pinned = hasPinned(root);
                    const shopNow = hasShopNowCta(root);
                    if (!pinned && !shopNow) continue;
                    rows.push({
                        idx: i,
                        rootId: root.id || null,
                        pinnedId: firstPinnedId(root),
                        shopNow,
                        snippet: (root.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 120),
                    });
                }
                return rows;
            }"""
        )
        out: list[str] = []
        if isinstance(rows, list):
            for row in rows[:10]:
                if not isinstance(row, dict):
                    continue
                out.append(
                    "idx="
                    f"{row.get('idx')} rootId={row.get('rootId')} pinnedId={row.get('pinnedId')} "
                    f"shopNow={row.get('shopNow')} snippet={row.get('snippet')}"
                )
        return out
    except Exception:
        return []


def _extract_products_ui_pcs_global_debug(page) -> list[str]:
    try:
        rows = page.evaluate(
            """() => {
                const normalize = (text) => (text || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                const rows = [];
                const stack = [document.documentElement];

                const cssPath = (el) => {
                    const parts = [];
                    let cur = el;
                    for (let i = 0; i < 5 && cur && cur.nodeType === Node.ELEMENT_NODE; i += 1) {
                        const tag = (cur.tagName || '').toLowerCase();
                        const id = cur.id ? `#${cur.id}` : '';
                        const cls = typeof cur.className === 'string'
                            ? cur.className.split(/\\s+/).filter(Boolean).slice(0, 2).map((c) => `.${c}`).join('')
                            : '';
                        parts.push(`${tag}${id}${cls}`);
                        cur = cur.parentElement;
                    }
                    return parts.join(' <- ');
                };

                while (stack.length) {
                    const node = stack.pop();
                    if (!node) continue;

                    if (node.nodeType === Node.ELEMENT_NODE) {
                        const el = node;
                        const isPinned = Boolean(el.id && /^pinned-content-/i.test(el.id));
                        let hasShopNowCta = false;
                        const text = normalize(el.textContent || '');
                        const isCtaNode =
                            el.tagName === 'A' ||
                            el.tagName === 'BUTTON' ||
                            (el.getAttribute && el.getAttribute('role') === 'button');
                        if (isCtaNode && /(^|\\s)shop\\s+now(\\s|$)/i.test(text)) {
                            hasShopNowCta = true;
                        }

                        if (isPinned || hasShopNowCta) {
                            rows.push({
                                pinned: isPinned,
                                shopNow: hasShopNowCta,
                                tag: (el.tagName || '').toLowerCase(),
                                id: el.id || null,
                                cls: typeof el.className === 'string' ? el.className : null,
                                path: cssPath(el),
                                snippet: (el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 140),
                            });
                            if (rows.length >= 50) break;
                        }

                        if (el.shadowRoot) stack.push(el.shadowRoot);
                        const children = el.children || [];
                        for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        continue;
                    }

                    if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) {
                        const children = node.children || [];
                        for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                    }
                }
                return rows;
            }"""
        )
        out: list[str] = []
        if isinstance(rows, list):
            for row in rows[:20]:
                if not isinstance(row, dict):
                    continue
                out.append(
                    "pinned="
                    f"{row.get('pinned')} shopNow={row.get('shopNow')} tag={row.get('tag')} "
                    f"id={row.get('id')} path={row.get('path')} snippet={row.get('snippet')}"
                )
        return out
    except Exception:
        return []


def _extract_products_total_ui_pagination(page) -> int | None:
    try:
        raw = page.evaluate(
            """() => {
                const node = document.querySelector('#plp-srlp-top-pagination > div.top-pagination-product-number');
                return node ? node.textContent : null;
            }"""
        )
    except Exception:
        raw = None
    return _parse_products_total_text(raw)


def _pagination_current_page(page) -> int | None:
    try:
        current = page.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 0 && rect.height > 0;
                };

                const elements = [];
                const stack = [document];
                while (stack.length) {
                    const node = stack.pop();
                    if (!node) continue;
                    if (node.nodeType === Node.ELEMENT_NODE) {
                        elements.push(node);
                        if (node.shadowRoot) stack.push(node.shadowRoot);
                        const children = node.children || [];
                        for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        continue;
                    }
                    if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE || node.nodeType === Node.DOCUMENT_NODE) {
                        const children = node.children || [];
                        for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                    }
                }

                const toPageNumber = (value) => {
                    if (value == null) return null;
                    const text = String(value).trim();
                    const m = text.match(/^\\d+$/);
                    return m ? parseInt(m[0], 10) : null;
                };

                const candidates = [];
                for (const el of elements) {
                    if (!isVisible(el)) continue;
                    const ariaCurrent = (el.getAttribute('aria-current') || '').toLowerCase();
                    const dataPage = el.getAttribute('data-page');
                    const text = (el.textContent || '').trim();
                    const className = (el.className || '').toString().toLowerCase();
                    const selected =
                        ariaCurrent === 'page' ||
                        className.includes('active') ||
                        className.includes('selected') ||
                        className.includes('current');
                    if (!selected) continue;
                    const pageNum = toPageNumber(dataPage) ?? toPageNumber(text);
                    if (pageNum != null) candidates.push(pageNum);
                }
                if (candidates.length) return candidates[0];
                return null;
            }"""
        )
    except Exception:
        return None
    if isinstance(current, int) and current > 0:
        return current
    return None


def _wait_for_pagination_page(page, target_page: int, timeout_ms: int = 12000) -> bool:
    deadline = datetime.now().timestamp() + (timeout_ms / 1000.0)
    while datetime.now().timestamp() < deadline:
        current_page = _pagination_current_page(page)
        if current_page == target_page:
            return True
        page.wait_for_timeout(250)
    return False


def _navigate_to_page_via_url(page, target_page: int, view_size: int | None) -> bool:
    current_url = page.url
    if not current_url:
        return False
    parsed = urlparse(current_url)
    if not parsed.query:
        return False
    target_page = max(1, int(target_page))
    start_index = None
    if isinstance(view_size, int) and view_size > 0:
        start_index = (target_page - 1) * view_size

    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    replaced = False
    out_pairs: list[tuple[str, str]] = []
    for key, value in pairs:
        lower = key.lower()
        if lower in {"page", "p", "pg"}:
            out_pairs.append((key, str(target_page)))
            replaced = True
        elif lower in {"start", "startindex", "offset", "from"} and start_index is not None:
            out_pairs.append((key, str(start_index)))
            replaced = True
        else:
            out_pairs.append((key, value))
    if not replaced:
        return False

    new_query = urlencode(out_pairs, doseq=True)
    target_url = urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))
    try:
        page.goto(target_url, wait_until="commit")
        return True
    except Exception:
        return False


def _navigate_to_page(page, target_page: int, allow_next_fallback: bool = True) -> bool:
    # Prefer explicit controls for the requested page.
    target_page = max(1, int(target_page))
    clicked = False
    try:
        clicked = bool(
            page.evaluate(
                """(pageNumber, allowNext) => {
                    const isVisible = (el) => {
                        if (!el) return false;
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 0 && rect.height > 0;
                    };
                    const isDisabled = (el) => {
                        if (!el) return true;
                        const ariaDisabled = (el.getAttribute('aria-disabled') || '').toLowerCase();
                        if (ariaDisabled === 'true') return true;
                        if (el.hasAttribute('disabled')) return true;
                        const cls = (el.className || '').toString().toLowerCase();
                        return cls.includes('disabled');
                    };
                    const normalize = (v) => (v || '').toString().trim().toLowerCase();
                    const target = String(pageNumber);

                    const elements = [];
                    const stack = [document];
                    while (stack.length) {
                        const node = stack.pop();
                        if (!node) continue;
                        if (node.nodeType === Node.ELEMENT_NODE) {
                            elements.push(node);
                            if (node.shadowRoot) stack.push(node.shadowRoot);
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                            continue;
                        }
                        if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE || node.nodeType === Node.DOCUMENT_NODE) {
                            const children = node.children || [];
                            for (let i = 0; i < children.length; i += 1) stack.push(children[i]);
                        }
                    }

                    const isPaginationLike = (el) => {
                        const id = normalize(el.id);
                        const cls = normalize(el.className);
                        return id.includes('pagination') || cls.includes('pagination');
                    };
                    const hasPaginationAncestor = (el) => {
                        let cur = el;
                        while (cur && cur !== document.documentElement) {
                            if (isPaginationLike(cur)) return true;
                            cur = cur.parentElement || cur.host || null;
                        }
                        return false;
                    };

                    const parsePageNumber = (value) => {
                        if (value == null) return null;
                        const text = String(value).trim().toLowerCase();
                        if (!text) return null;
                        const exact = text.match(/^\\d+$/);
                        if (exact) return parseInt(exact[0], 10);
                        const pageNumber = text.match(/page\\s*(?:number\\s*)?(\\d+)/i);
                        if (pageNumber) return parseInt(pageNumber[1], 10);
                        const queryNumber = text.match(/[?&]page=(\\d+)/i);
                        if (queryNumber) return parseInt(queryNumber[1], 10);
                        return null;
                    };
                    const triggerClick = (el) => {
                        if (!el) return false;
                        try {
                            el.scrollIntoView({ block: 'center', inline: 'center' });
                        } catch (_e) {}
                        const clickTargets = [el];
                        const inner = el.querySelector?.('a,button,[role="button"],[role="link"],span,div');
                        if (inner && inner !== el) clickTargets.push(inner);
                        for (const targetEl of clickTargets) {
                            try {
                                targetEl.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true }));
                            } catch (_e) {}
                            try {
                                targetEl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
                                targetEl.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true }));
                                targetEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                            } catch (_e) {}
                            try {
                                targetEl.click();
                            } catch (_e) {}
                        }
                        return true;
                    };

                    const clickables = elements.filter((el) => {
                        const tag = (el.tagName || '').toLowerCase();
                        const role = normalize(el.getAttribute('role'));
                        const aria = normalize(el.getAttribute('aria-label'));
                        const cls = normalize(el.className);
                        const hasPageSemantics =
                            aria.includes('page') ||
                            cls.includes('bottom-pagination-number') ||
                            cls.includes('top-pagination-number') ||
                            parsePageNumber(el.textContent) != null;
                        const isNativeClickable = tag === 'a' || tag === 'button' || role === 'link' || role === 'button';
                        if (!(isNativeClickable || hasPageSemantics)) return false;
                        return isVisible(el) && !isDisabled(el);
                    });

                    const prioritized = clickables
                        .filter((el) => hasPaginationAncestor(el))
                        .concat(clickables.filter((el) => !hasPaginationAncestor(el)));

                    for (const el of prioritized) {
                        const text = normalize(el.textContent);
                        const aria = normalize(el.getAttribute('aria-label'));
                        const href = normalize(el.getAttribute('href'));
                        const dataPage = normalize(el.getAttribute('data-page'));
                        const pageByText = parsePageNumber(text);
                        const pageByAria = parsePageNumber(aria);
                        const pageByHref = parsePageNumber(href);
                        const pageByData = parsePageNumber(dataPage);
                        const matchesTargetPage =
                            text === target ||
                            aria === target ||
                            pageByText === pageNumber ||
                            pageByAria === pageNumber ||
                            pageByHref === pageNumber ||
                            pageByData === pageNumber;
                        if (matchesTargetPage) {
                            return triggerClick(el);
                        }
                    }

                    if (allowNext) {
                        const iconContainers = prioritized.filter((el) => normalize(el.className).includes('icon-container'));
                        if (iconContainers.length) {
                            let rightMost = iconContainers[0];
                            for (const iconEl of iconContainers) {
                                const r = iconEl.getBoundingClientRect();
                                const rr = rightMost.getBoundingClientRect();
                                if (r.left > rr.left) rightMost = iconEl;
                            }
                            return triggerClick(rightMost);
                        }
                        for (const el of prioritized) {
                            const text = normalize(el.textContent);
                            const aria = normalize(el.getAttribute('aria-label'));
                            const rel = normalize(el.getAttribute('rel'));
                            const looksLikeNext =
                                aria.includes('next') ||
                                aria.includes('last page') ||
                                rel === 'next' ||
                                text === '>' ||
                                text === '>>' ||
                                text === '›' ||
                                text === '»' ||
                                text === 'next';
                            if (looksLikeNext) {
                                return triggerClick(el);
                            }
                        }
                    }
                    return false;
                }""",
                target_page,
                allow_next_fallback,
            )
        )
    except Exception:
        clicked = False
    if clicked:
        return True

    candidates = [
        page.locator("#plp-srlp-top-pagination a").filter(has_text=re.compile(rf"^\s*{target_page}\s*$")),
        page.locator("#plp-srlp-top-pagination button").filter(has_text=re.compile(rf"^\s*{target_page}\s*$")),
        page.locator("#plp-srlp-bottom-pagination a").filter(has_text=re.compile(rf"^\s*{target_page}\s*$")),
        page.locator("#plp-srlp-bottom-pagination button").filter(has_text=re.compile(rf"^\s*{target_page}\s*$")),
    ]
    for candidate in candidates:
        try:
            if candidate.count() > 0 and candidate.first.is_visible():
                candidate.first.click()
                return True
        except Exception:
            continue

    if not allow_next_fallback:
        return False
    next_candidates = [
        page.locator("#plp-srlp-top-pagination [aria-label*='next' i]"),
        page.locator("#plp-srlp-bottom-pagination [aria-label*='next' i]"),
        page.locator("a[aria-label*='next page' i], button[aria-label*='next page' i]"),
        page.locator("a[rel='next'], button[rel='next']"),
    ]
    for candidate in next_candidates:
        try:
            if candidate.count() > 0 and candidate.first.is_visible():
                candidate.first.click()
                return True
        except Exception:
            continue
    return False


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
    search_mode: str | None = None,
    navigate_to_other_page: bool = False,
    navigate_to_page: int = 1,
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

    target_page = 1
    try:
        parsed_page = int(navigate_to_page)
        target_page = min(10, max(1, parsed_page))
    except (TypeError, ValueError):
        target_page = 1
    if not navigate_to_other_page:
        target_page = 1
    pcs_debug_lines: list[str] = []
    pcs_global_debug_lines: list[str] = []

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
        applied_filters: list[tuple[str, str]] = []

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

        if not apply_filters:
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except PlaywrightTimeoutError:
                pass

        def _wait_for_sort_and_size_controls(timeout_ms: int = 15000) -> None:
            try:
                page.wait_for_selector("select#sort-list", state="attached", timeout=timeout_ms)
            except Exception:
                pass
            try:
                page.wait_for_selector(
                    "select[name*='view' i], select[id*='view' i], [data-testid*='view' i]",
                    state="attached",
                    timeout=timeout_ms,
                )
            except Exception:
                pass

        def _wait_for_filters_ready_for_modal(timeout_ms: int = 20000) -> None:
            root_selector = (
                "#plp-srlp-content-wrapper > div > "
                "div.plp-srlp-filters.hmf-display-none.hmf-display-lg-block.hmf-col.hmf-px-0"
            )
            headers_selector = (
                "button[aria-controls], button[aria-expanded], "
                "[role='button'][aria-controls], [role='button'][aria-expanded]"
            )
            try:
                page.wait_for_selector(root_selector, state="visible", timeout=timeout_ms)
            except Exception:
                pass
            try:
                page.wait_for_selector(f"{root_selector} {headers_selector}", state="attached", timeout=timeout_ms)
            except Exception:
                pass

        view_size: int | None = None
        try:
            view_size = int(size_value) if size_value else None
        except ValueError:
            view_size = None
        effective_search_mode = search_mode if search_type == "Search" else None
        ctx = ValidationContext(
            store=store,
            date_str=datetime.now().strftime("%Y-%m-%d"),
            apply_filters=apply_filters,
            view_size=view_size,
            search_mode=effective_search_mode,
            search_type=search_type,
            sort_value_expected=normalized_sort or default_sort,
            navigate_to_page=target_page,
        )

        filters_to_apply: dict[str, list[str]] | None = None
        filter_preview: list[dict] = []
        # Always compute filter header count for validation, regardless of apply_filters.
        if search_type in {"Search", "Browse"}:
            if needs_sort or needs_size:
                _wait_for_sort_and_size_controls()
            if needs_sort:
                _set_sort_value(page, normalized_sort)
            if needs_size:
                _apply_size_if_needed(page, size_value=size_value)
            if needs_sort or needs_size:
                # Capture immediately after sort/view are applied.
                captured_payloads.clear()
                capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False
            _wait_for_filters_ready_for_modal()
            filter_headers = _extract_filter_headers(page)
            ctx.filter_headers_ui = filter_headers
            ctx.filter_header_count = len(filter_headers)
            if apply_filters:
                _expand_all_filter_accordions(page)
                filter_preview = _extract_filter_preview(page)
                # Filters DOM snapshot and header txt disabled.
        if apply_filters:
            filters_to_apply = show_filters_modal(filter_preview)
            print(f"[modal filtros] apply_filters={apply_filters} selections={filters_to_apply}")
            if filters_to_apply is None:
                browser.close()
                return SearchResult(payload_paths=[])
            ctx.selected_filter_header_count = sum(1 for values in filters_to_apply.values() if values)

        if apply_filters:
            if filters_to_apply:
                print(f"[filters-ui] applying selections: {filters_to_apply}")
                _apply_filters(page, filter_preview, filters_to_apply)
                for facet_name, values in filters_to_apply.items():
                    for value_text in values:
                        applied_filters.append((facet_name, value_text))
                # Start capture immediately after the last filter click (no pre-load wait).
                captured_payloads.clear()
                capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False
                # Recompute headers after capture, since UI facets can change.
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except PlaywrightTimeoutError:
                    pass
                _wait_for_filters_ready_for_modal()
                filter_headers = _extract_filter_headers(page)
                ctx.filter_headers_ui = filter_headers
                ctx.filter_header_count = len(filter_headers)

        effective_target_page = target_page
        if isinstance(ctx.view_size, int) and ctx.view_size > 0:
            total_for_pagination = _extract_products_total_ui_pagination(page)
            if total_for_pagination is None:
                total_for_pagination = _extract_products_total_ui(page)
            if isinstance(total_for_pagination, int) and total_for_pagination > 0:
                max_available_page = max(1, (total_for_pagination + ctx.view_size - 1) // ctx.view_size)
                if target_page > max_available_page:
                    print(
                        f"[pagination] requested page {target_page} exceeds max page {max_available_page} "
                        f"for current result set"
                    )
                    effective_target_page = max_available_page
                    ctx.navigate_to_page = effective_target_page

        if effective_target_page > 1:
            moved_to_target_page = False
            for next_page in range(2, effective_target_page + 1):
                moved_step = False
                for attempt in range(1, 4):
                    moved_step = _navigate_to_page(page, next_page, allow_next_fallback=True)
                    if not moved_step:
                        moved_step = _navigate_to_page_via_url(page, next_page, ctx.view_size)
                        if not moved_step:
                            continue
                    if _wait_for_pagination_page(page, next_page, timeout_ms=12000):
                        break
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=12000)
                    except PlaywrightTimeoutError:
                        pass
                    moved_step = _wait_for_pagination_page(page, next_page, timeout_ms=4000)
                    if moved_step:
                        break
                    if attempt == 3:
                        print(f"[pagination] page transition not confirmed for target={next_page}")
                if not moved_step:
                    moved_to_target_page = False
                    break
                moved_to_target_page = True
            if moved_to_target_page:
                print(f"[pagination] moved to page {effective_target_page}")
                # When page navigation is requested, capture events from that action.
                captured_payloads.clear()
                capture_enabled = True
                page.wait_for_timeout(15000)
                capture_enabled = False
                try:
                    page.wait_for_load_state("networkidle", timeout=15000)
                except PlaywrightTimeoutError:
                    pass
            else:
                print(f"[pagination] could not move to page {effective_target_page}")

        ctx.total_products_ui = _extract_products_total_ui(page)
        ctx.total_products_ui_sp = _extract_products_total_ui_sp(page)
        ctx.total_products_ui_pcs = _extract_products_total_ui_pcs(page)
        pcs_debug_lines = _extract_products_ui_pcs_debug(page)
        pcs_global_debug_lines = _extract_products_ui_pcs_global_debug(page)
        ctx.total_products_ui_pagination = _extract_products_total_ui_pagination(page)
        ctx.items_per_row_ui = _extract_items_per_row_ui(page)
        ctx.view_size_ui = _extract_view_size_ui(page)
        ctx.sort_index_ui = _extract_sort_index_ui(page)
        if ctx.total_products_ui is None:
            try:
                page.wait_for_selector(
                    "#plp-srlp-top-pagination",
                    state="attached",
                    timeout=2000,
                )
            except Exception:
                pass
            ctx.total_products_ui = _extract_products_total_ui(page)
            if ctx.total_products_ui is None:
                try:
                    raw = page.evaluate(
                        """() => {
                            const root = document.querySelector('#plp-srlp-top-pagination');
                            return root ? root.innerText : null;
                        }"""
                    )
                except Exception:
                    raw = None
                if raw:
                    print(f"- Products Total (UI) raw: {raw}")
                    ctx.total_products_ui = _parse_products_total_text(raw)
        if ctx.total_products_ui_sp is None:
            ctx.total_products_ui_sp = _extract_products_total_ui_sp(page)
        if ctx.total_products_ui_pagination is None:
            ctx.total_products_ui_pagination = _extract_products_total_ui_pagination(page)

        if keep_open:
            try:
                page.wait_for_event("close")
            except PlaywrightTimeoutError:
                pass
        browser.close()

    payload_paths: list[str] = []
    validation_summary: dict[str, dict[str, int]] = {
        event_type: {"total": 0, "ok": 0, "error": 0}
        for event_type in SUMMARY_EVENT_ORDER
    }
    if not captured_payloads:
        marker = run_dir / "NO_API_CALLS_FOUND.txt"
        marker.write_text("No ml/v1/events fetch requests were captured.\n", encoding="utf-8")
        print("Resumen de ejecución:")
        print(f"- Store: {store}")
        print(f"- URL: {url}")
        print(f"- Search Type: {search_type}")
        print(f"- Apply Filters: {apply_filters}")
        if applied_filters:
            print(f"- Filters Applied: {applied_filters}")
        else:
            print("- Filters Applied: []")
        print(f"- Sort: {normalized_sort or default_sort}")
        print(f"- Size: {size_value or '48'}")
        print(f"- Payloads Captured: 0")
        print(f"- Run Dir: {run_dir}")
        items_actual_label = str(ctx.items_actual) if ctx.items_actual is not None else "not found"
        ui_count_label = str(ctx.total_products_ui) if ctx.total_products_ui is not None else "not found"
        print(f"- Items S JSON vs S UI: items={items_actual_label} ui={ui_count_label}")
        pcs_count_label = str(ctx.total_products_ui_pcs) if ctx.total_products_ui_pcs is not None else "not found"
        print(f"- PCS Items (UI): {pcs_count_label}")
        if pcs_debug_lines:
            print(f"- PCS Debug ({len(pcs_debug_lines)}):")
            for row in pcs_debug_lines:
                print(f"  {row}")
        else:
            print("- PCS Debug: no candidates found")
        if pcs_global_debug_lines:
            print(f"- PCS Global Debug ({len(pcs_global_debug_lines)}):")
            for row in pcs_global_debug_lines:
                print(f"  {row}")
        else:
            print("- PCS Global Debug: no pinned/shop-now nodes found")
        _print_validation_summary(validation_summary)
        return SearchResult(payload_paths=payload_paths)

    # ctx is initialized earlier inside run_search
    last_payload_index_by_type: dict[str, int] = {}
    last_s_id: str | None = None
    for idx, payload in enumerate(captured_payloads, start=1):
        if not isinstance(payload, dict):
            continue
        payload_data = payload.get("payload")
        if not isinstance(payload_data, dict):
            continue
        event_type = payload_data.get("type")
        if event_type == "S":
            event_id = payload_data.get("id")
            if isinstance(event_id, str) and event_id:
                last_s_id = event_id
        if isinstance(event_type, str) and event_type:
            last_payload_index_by_type[event_type] = idx
    if isinstance(last_s_id, str) and last_s_id:
        ctx.last_event_id = last_s_id
    for index, payload in enumerate(captured_payloads, start=1):
        event_type = None
        if isinstance(payload, dict):
            payload_data = payload.get("payload")
            if isinstance(payload_data, dict):
                event_type = payload_data.get("type")
        is_last_for_type = bool(
            isinstance(event_type, str)
            and event_type
            and last_payload_index_by_type.get(event_type) == index
        )
        ctx.is_last_i_event = bool(event_type == "I" and is_last_for_type)

        global_errors, global_checks = _validate_global_payload(payload, ctx)

        run_personal = bool(
            is_last_for_type
            and isinstance(event_type, str)
            and event_type in PERSONAL_VALIDATION_LAST_EVENT_TYPES
        )
        if run_personal:
            personal_errors, personal_checks = _validate_personal_payload(payload, ctx)
        else:
            personal_errors, personal_checks = [], 0

        validation_errors = global_errors + personal_errors
        validations_count = global_checks + personal_checks
        is_valid = not validation_errors
        if validation_errors:
            print(f"[validate] type={event_type} errors={validation_errors}")
        summary_key = event_type or "unknown"
        if summary_key not in validation_summary:
            validation_summary[summary_key] = {"total": 0, "ok": 0, "error": 0}
        validation_summary[summary_key]["total"] += validations_count
        ok_count = max(0, validations_count - len(validation_errors))
        validation_summary[summary_key]["ok"] += ok_count
        validation_summary[summary_key]["error"] += len(validation_errors)
        result_tag = "OK" if is_valid else "ERROR"
        payload_file = _payload_file_path(run_dir, index, event_type, result_tag)
        payload_file.write_text(
            json.dumps(payload, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        payload_paths.append(str(payload_file))

    print("Resumen de ejecución:")
    print(f"- Store: {store}")
    print(f"- URL: {url}")
    print(f"- Search Type: {search_type}")
    print(f"- Apply Filters: {apply_filters}")
    if applied_filters:
        print(f"- Filters Applied: {applied_filters}")
    else:
        print("- Filters Applied: []")
    print(f"- Sort: {normalized_sort or default_sort}")
    print(f"- Size: {size_value or '48'}")
    print(f"- Payloads Captured: {len(payload_paths)}")
    print(f"- Run Dir: {run_dir}")
    items_actual_label = str(ctx.items_actual) if ctx.items_actual is not None else "not found"
    ui_count_label = str(ctx.total_products_ui) if ctx.total_products_ui is not None else "not found"
    print(f"- Items S JSON vs S UI: items={items_actual_label} ui={ui_count_label}")
    pcs_count_label = str(ctx.total_products_ui_pcs) if ctx.total_products_ui_pcs is not None else "not found"
    print(f"- PCS Items (UI): {pcs_count_label}")
    if pcs_debug_lines:
        print(f"- PCS Debug ({len(pcs_debug_lines)}):")
        for row in pcs_debug_lines:
            print(f"  {row}")
    else:
        print("- PCS Debug: no candidates found")
    if pcs_global_debug_lines:
        print(f"- PCS Global Debug ({len(pcs_global_debug_lines)}):")
        for row in pcs_global_debug_lines:
            print(f"  {row}")
    else:
        print("- PCS Global Debug: no pinned/shop-now nodes found")
    if ctx.filter_headers_ui is not None:
        print(f"- Filter headers UI list ({len(ctx.filter_headers_ui)}): {ctx.filter_headers_ui}")
    if ctx.filter_header_count is not None and ctx.facets_actual is not None:
        print(f"- Filters count: UI={ctx.filter_header_count} JsonAdjusted={ctx.facets_expected}")
    _print_validation_summary(validation_summary)

    return SearchResult(payload_paths=payload_paths)
