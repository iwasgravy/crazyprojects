from __future__ import annotations

import tkinter as tk
from tkinter import messagebox


def show_test_data_modal() -> dict | None:
    root = tk.Tk()
    root.withdraw()

    dialog = tk.Toplevel(root)
    dialog.title("Test Data")
    dialog.resizable(False, False)
    dialog.grab_set()

    store_var = tk.StringVar(value="DSG")
    search_type_var = tk.StringVar(value="Search")
    term_var = tk.StringVar()
    family_page_var = tk.StringVar()
    sort_var = tk.StringVar(value="Most Relevant")
    size_var = tk.StringVar(value="48")
    apply_filters_var = tk.BooleanVar(value=False)
    result: dict | None = None

    def _set_sort_options(options: list[str], default_value: str):
        menu = sort_menu["menu"]
        menu.delete(0, "end")
        for option in options:
            menu.add_command(label=option, command=lambda value=option: sort_var.set(value))
        sort_var.set(default_value)

    def set_mode():
        if search_type_var.get() == "Search":
            term_frame.grid()
            family_frame.grid_remove()
            _set_sort_options(
                [
                    "Most Relevant",
                    "Top Sellers",
                    "Savings High to Low",
                    "Price Low to High",
                    "Price High to Low",
                    "New Products",
                    "Brand (A-Z)",
                ],
                "Most Relevant",
            )
        else:
            term_frame.grid_remove()
            family_frame.grid()
            _set_sort_options(
                [
                    "Top Sellers",
                    "Savings High to Low",
                    "Price Low to High",
                    "Price High to Low",
                    "New Products",
                    "Brand (A-Z)",
                    "Featured",
                ],
                "Featured",
            )

    def on_run():
        nonlocal result
        search_type = search_type_var.get()
        term = term_var.get().strip()
        family_page = family_page_var.get().strip()

        if search_type == "Search" and not term:
            messagebox.showwarning("Missing data", "Please enter a term.")
            return
        if search_type == "Browse" and not family_page:
            messagebox.showwarning("Missing data", "Please enter a family page.")
            return

        result = {
            "store": store_var.get(),
            "search_type": search_type,
            "term": term,
            "family_page": family_page,
            "sort": sort_var.get(),
            "size": size_var.get(),
            "apply_filters": apply_filters_var.get(),
        }
        dialog.destroy()

    def on_cancel():
        dialog.destroy()

    container = tk.Frame(dialog, padx=16, pady=16)
    container.grid(row=0, column=0)
    # Keep a stable size so the window doesn't jump when widgets show/hide.
    dialog.geometry("420x360")
    dialog.minsize(420, 360)

    tk.Label(container, text="Store").grid(row=0, column=0, sticky="w")
    store_menu = tk.OptionMenu(container, store_var, "DSG", "GG", "PL")
    store_menu.grid(row=0, column=1, sticky="ew", padx=(8, 0))

    tk.Label(container, text="Search Type").grid(row=1, column=0, sticky="w", pady=(8, 0))
    search_menu = tk.OptionMenu(container, search_type_var, "Search", "Browse", command=lambda _: set_mode())
    search_menu.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

    tk.Label(container, text="Sort").grid(row=3, column=0, sticky="w", pady=(8, 0))
    sort_menu = tk.OptionMenu(
        container,
        sort_var,
        "Most Relevant",
        "Top Sellers",
        "Savings High to Low",
        "Price Low to High",
        "Price High to Low",
        "New Products",
        "Brand (A-Z)",
        "Featured",
    )
    sort_menu.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

    tk.Label(container, text="View").grid(row=4, column=0, sticky="w", pady=(8, 0))
    size_menu = tk.OptionMenu(container, size_var, "48", "96", "144")
    size_menu.grid(row=4, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

    apply_filters_check = tk.Checkbutton(container, text="Apply filters?", variable=apply_filters_var)
    apply_filters_check.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))

    term_frame = tk.Frame(container)
    tk.Label(term_frame, text="Term").grid(row=0, column=0, sticky="w")
    tk.Entry(term_frame, textvariable=term_var, width=30).grid(row=0, column=1, sticky="ew", padx=(8, 0))
    term_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))

    family_frame = tk.Frame(container)
    tk.Label(family_frame, text="Family Page").grid(row=0, column=0, sticky="w")
    tk.Entry(family_frame, textvariable=family_page_var, width=30).grid(
        row=0, column=1, sticky="ew", padx=(8, 0)
    )
    family_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
    family_frame.grid_remove()

    button_frame = tk.Frame(container)
    button_frame.grid(row=6, column=0, columnspan=2, pady=(12, 0))
    tk.Button(button_frame, text="Run!", command=on_run, width=10).grid(row=0, column=0, padx=(0, 8))
    tk.Button(button_frame, text="Cancel", command=on_cancel, width=10).grid(row=0, column=1)

    set_mode()
    dialog.protocol("WM_DELETE_WINDOW", on_cancel)
    dialog.wait_window()
    root.destroy()
    return result


def show_filters_modal(facets: list[dict]) -> dict[str, list[str]] | None:
    root = tk.Tk()
    root.withdraw()

    dialog = tk.Toplevel(root)
    dialog.title("Select Filters")
    dialog.resizable(True, True)
    dialog.grab_set()

    selections: dict[str, list[str]] = {}
    result: dict[str, list[str]] | None = None

    container = tk.Frame(dialog, padx=16, pady=16)
    container.grid(row=0, column=0, sticky="nsew")

    dialog.rowconfigure(0, weight=1)
    dialog.columnconfigure(0, weight=1)

    tk.Label(container, text="Apply filters: ON").grid(row=0, column=0, sticky="w", pady=(0, 8))

    canvas = tk.Canvas(container, borderwidth=0, highlightthickness=0)
    scroll = tk.Scrollbar(container, orient="vertical", command=canvas.yview)
    scrollable = tk.Frame(canvas)
    scrollable.bind(
        "<Configure>",
        lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
    )
    canvas.create_window((0, 0), window=scrollable, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)

    canvas.grid(row=1, column=0, sticky="nsew")
    scroll.grid(row=1, column=1, sticky="ns")
    container.rowconfigure(1, weight=1)
    container.columnconfigure(0, weight=1)

    if not facets:
        tk.Label(scrollable, text="No filters found.").grid(row=0, column=0, sticky="w")
    else:
        row_idx = 0

        def _normalize_options(raw_values: list[dict]) -> list[tuple[str, str]]:
            options: list[tuple[str, str]] = []
            for value in raw_values:
                if not isinstance(value, dict):
                    continue
                label = value.get("value") or value.get("label") or value.get("name")
                count = value.get("count")
                if label:
                    display = f"{label} ({count})" if count else str(label)
                    options.append((str(label), display))
            return options

        for facet in facets:
            name = facet.get("name") or "Unknown"
            values = facet.get("values") or facet.get("options") or []
            options = _normalize_options(values)
            selections[name] = []

            header_frame = tk.Frame(scrollable)
            header_frame.grid(row=row_idx, column=0, sticky="ew", pady=(8, 0))
            row_idx += 1

            expanded = tk.BooleanVar(value=False)
            toggle_text = tk.StringVar(value=f"▶ {name}")

            content_frame = tk.Frame(scrollable)
            content_frame.grid(row=row_idx, column=0, sticky="ew")
            content_frame.grid_remove()
            row_idx += 1

            def _toggle_section(var=expanded, label_var=toggle_text, content=content_frame, title=name):
                if var.get():
                    var.set(False)
                    label_var.set(f"▶ {title}")
                    content.grid_remove()
                else:
                    var.set(True)
                    label_var.set(f"▼ {title}")
                    content.grid()

            tk.Button(
                header_frame,
                textvariable=toggle_text,
                command=_toggle_section,
                relief="flat",
                anchor="w",
            ).grid(row=0, column=0, sticky="w")

            for value_label, display_label in options:
                var = tk.BooleanVar(value=False)

                def _toggle(v=var, facet_name=name, value_label=value_label):
                    if v.get():
                        selections[facet_name].append(value_label)
                    elif value_label in selections[facet_name]:
                        selections[facet_name].remove(value_label)

                cb = tk.Checkbutton(content_frame, text=display_label, variable=var, command=_toggle)
                cb.grid(sticky="w")

    button_frame = tk.Frame(container)
    button_frame.grid(row=1, column=0, pady=(12, 0), sticky="e")

    def on_run():
        nonlocal result
        # Drop empty selections.
        result = {k: v for k, v in selections.items() if v}
        dialog.destroy()

    def on_cancel():
        dialog.destroy()

    tk.Button(button_frame, text="Apply Filters", command=on_run, width=14).grid(
        row=0, column=0, padx=(0, 8)
    )
    tk.Button(button_frame, text="Cancel", command=on_cancel, width=10).grid(row=0, column=1)

    def on_timeout():
        dialog.destroy()

    dialog.geometry("520x520")
    dialog.minsize(520, 520)
    dialog.protocol("WM_DELETE_WINDOW", on_cancel)
    dialog.after(300000, on_timeout)
    dialog.wait_window()
    root.destroy()
    return result
