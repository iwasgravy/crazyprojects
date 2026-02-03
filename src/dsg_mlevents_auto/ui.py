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
    view_var = tk.StringVar(value="48")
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
            "view": view_var.get(),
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
    view_menu = tk.OptionMenu(container, view_var, "48", "96", "144")
    view_menu.grid(row=4, column=1, sticky="ew", padx=(8, 0), pady=(8, 0))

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
