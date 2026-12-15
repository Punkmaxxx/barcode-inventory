#!/usr/bin/env python3
"""Barcode Inventory Scanner (GUI) — macOS-inspired redesign.

Built for a standard wireless barcode scanner in HID / keyboard-wedge
mode: the scanner types the UPC digits very fast and finishes with Enter.
That burst is detected by keystroke timing and treated as a scan no matter
which widget currently has focus. You can also click the entry box, type
or paste a UPC/EAN and press Enter.

Each new code is looked up online (UPCitemdb + Open Food Facts merged),
stored in SQLite, and every scan increments quantity_on_hand.

Databases are labeled (for example, one per grocery-store aisle). Pick a
label in the Database dropdown; "New database..." creates a labeled
database and switches to it. Each label is a file in the databases/
folder next to this script (``Canned Goods`` -> ``databases/canned-goods.db``).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import queue
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from inventory_db import (ALL_FIELDS, DEFAULT_DATABASE_LABEL,
                          DatabaseRegistry, InventoryDB, display_label,
                          is_valid_gtin, lookup_and_report, normalize_code,
                          slugify)

try:  # pillow is optional - details window still shows the image URL
    from PIL import Image, ImageTk
except Exception:
    Image = ImageTk = None


# ── macOS-inspired style constants ───────────────────────────────────

MAC = {
    "bg": "#F5F5F7",            # window background
    "card": "#FFFFFF",          # card/panel background
    "sidebar": "#E8E8ED",       # secondary surface
    "accent": "#007AFF",        # iOS blue
    "accent_hover": "#0066D6",
    "green": "#34C759",
    "red": "#FF3B30",
    "orange": "#FF9500",
    "yellow": "#FFCC00",
    "text": "#1D1D1F",
    "secondary": "#86868B",
    "tertiary": "#C7C7CC",
    "border": "#D2D2D7",
    "separator": "#E5E5EA",
    "font": ("-apple-system", "SF Pro", "Helvetica Neue", "Segoe UI", "sans-serif"),
    "mono": ("SF Mono", "Menlo", "Consolas", "monospace"),
}

# ── Style setup ──────────────────────────────────────────────────────

def setup_mac_style(style: ttk.Style) -> None:
    """Configure ttk styles for a macOS-inspired appearance."""
    style.theme_use("clam")

    # General
    style.configure(".", background=MAC["bg"], foreground=MAC["text"],
                     font=MAC["font"] + (12,))
    style.configure("TFrame", background=MAC["bg"])
    style.configure("TLabel", background=MAC["bg"], foreground=MAC["text"],
                     font=MAC["font"] + (12,))
    style.configure("Bold.TLabel", font=MAC["font"] + (12, "bold"))
    style.configure("Small.TLabel", font=MAC["font"] + (10,), foreground=MAC["secondary"])
    style.configure("Header.TLabel", font=MAC["font"] + (18, "bold"), foreground=MAC["text"],
                     background=MAC["bg"])
    style.configure("Subtitle.TLabel", font=MAC["font"] + (11,), foreground=MAC["secondary"],
                     background=MAC["bg"])

    # Buttons — macOS-style rounded
    style.configure("TButton", font=MAC["font"] + (12,), padding=(14, 6),
                     background=MAC["card"], foreground=MAC["text"],
                     borderwidth=0, focusthickness=0)
    style.map("TButton",
              background=[("active", MAC["separator"]), ("pressed", MAC["tertiary"])],
              relief=[("pressed", "sunken")])

    style.configure("Accent.TButton", font=MAC["font"] + (12,), padding=(14, 6),
                     background=MAC["accent"], foreground="white",
                     borderwidth=0, focusthickness=0)
    style.map("Accent.TButton",
              background=[("active", MAC["accent_hover"]), ("pressed", "#0056B3")])

    # Entry / Combobox
    style.configure("TEntry", font=MAC["font"] + (13,), fieldbackground=MAC["card"],
                     borderwidth=1, relief="solid", padding=(8, 4))
    style.map("TEntry", fieldbackground=[("focus", "#FFFFFF")])

    style.configure("TCombobox", font=MAC["font"] + (12,), fieldbackground=MAC["card"],
                     borderwidth=1, relief="solid", padding=(6, 3),
                     arrowcolor=MAC["secondary"])
    style.map("TCombobox",
              fieldbackground=[("focus", "#FFFFFF")])

    # Treeview — table with alternating rows
    style.configure("Treeview", font=MAC["font"] + (12,), rowheight=30,
                     background=MAC["card"], fieldbackground=MAC["card"],
                     foreground=MAC["text"], borderwidth=0)
    style.configure("Treeview.Heading", font=MAC["font"] + (12, "bold"),
                     background=MAC["sidebar"], foreground=MAC["text"],
                     borderwidth=0, relief="flat", padding=(8, 6))
    style.map("Treeview",
              background=[("selected", MAC["accent"])],
              foreground=[("selected", "white")])
    style.map("Treeview.Heading",
              background=[("active", MAC["separator"])])

    # Scrollbar
    style.configure("TScrollbar", background=MAC["separator"],
                     troughcolor=MAC["bg"], borderwidth=0, arrowcolor=MAC["secondary"])
    style.map("TScrollbar", background=[("active", MAC["tertiary"])])

    # Labelframe
    style.configure("TLabelframe", background=MAC["bg"], borderwidth=0)
    style.configure("TLabelframe.Label", font=MAC["font"] + (12, "bold"),
                     background=MAC["bg"], foreground=MAC["text"])

    # Separator
    style.configure("TSeparator", background=MAC["separator"])


def is_rapid_sequence(times, max_gap: float = 0.08) -> bool:
    """True when every keystroke followed the previous within max_gap
    seconds. Scanners type in ~1-20 ms bursts; humans are much slower."""
    if len(times) < 2:
        return False
    return all(b - a <= max_gap for a, b in zip(times, times[1:]))


# ── Product detail popover ───────────────────────────────────────────

class DetailPopover(tk.Toplevel):
    """A macOS-style popover for product details."""

    def __init__(self, parent, row: dict, on_refresh=None):
        super().__init__(parent)
        self.row = row
        self.on_refresh = on_refresh
        self.title(f"{row['upc']} — Product Details")
        self.configure(bg=MAC["card"])
        self.resizable(True, True)
        self.minsize(520, 400)

        # Main card container
        outer = tk.Frame(self, bg=MAC["card"], padx=20, pady=20)
        outer.pack(fill="both", expand=True)

        # Product title
        title_text = row["title"] or "(unknown product)"
        tk.Label(outer, text=title_text, font=MAC["font"] + (16, "bold"),
                 fg=MAC["text"], bg=MAC["card"], anchor="w").pack(fill="x")

        # UPC & lookup status badge
        meta = tk.Frame(outer, bg=MAC["card"])
        meta.pack(fill="x", pady=(4, 12))
        tk.Label(meta, text=row["upc"], font=MAC["mono"] + (12,),
                 fg=MAC["secondary"], bg=MAC["card"]).pack(side="left")
        status = row.get("lookup_status", "")
        if status == "found":
            badge_fg = MAC["green"]
            badge_text = "✓ Identified online"
        else:
            badge_fg = MAC["orange"]
            badge_text = "? Not found online"
        tk.Label(meta, text=badge_text, font=MAC["font"] + (10,),
                 fg=badge_fg, bg=MAC["card"]).pack(side="left", padx=(12, 0))

        ttk.Separator(outer, orient="horizontal").pack(fill="x", pady=(0, 12))

        # Two-column grid
        grid = tk.Frame(outer, bg=MAC["card"])
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(1, weight=1)

        def fmt_price(key):
            val = row.get(key)
            if val is None or val == "":
                return "—"
            cur = row.get("currency") or ""
            try:
                return f"{cur} {float(val):,.2f}".strip()
            except (TypeError, ValueError):
                return str(val)

        fields = [
            ("Brand", row.get("brand") or "—"),
            ("Manufacturer", row.get("manufacturer") or "—"),
            ("Category", row.get("category") or "—"),
            ("Size", row.get("size") or "—"),
            ("Model", row.get("model") or "—"),
            ("Color", row.get("color") or "—"),
            ("Lowest price", fmt_price("lowest_price")),
            ("Highest price", fmt_price("highest_price")),
            ("Serving size", row.get("serving_size") or "—"),
            ("Quantity on hand", str(row.get("quantity_on_hand", 0))),
            ("Last scanned", row.get("last_scanned_at") or "—"),
            ("First added", row.get("created_at") or "—"),
        ]

        for i, (label, value) in enumerate(fields):
            tk.Label(grid, text=label, font=MAC["font"] + (11, "bold"),
                     fg=MAC["secondary"], bg=MAC["card"], anchor="e",
                     width=16).grid(row=i, column=0, sticky="ne", padx=(0, 10), pady=2)
            tk.Label(grid, text=value, font=MAC["font"] + (11,),
                     fg=MAC["text"], bg=MAC["card"], anchor="w",
                     wraplength=400, justify="left").grid(row=i, column=1, sticky="w", pady=2)

        # Nutrition
        r = len(fields)
        if row.get("nutriments"):
            tk.Label(grid, text="Nutrition", font=MAC["font"] + (11, "bold"),
                     fg=MAC["secondary"], bg=MAC["card"], anchor="e",
                     width=16).grid(row=r, column=0, sticky="ne", padx=(0, 10), pady=(8, 0))
            try:
                pretty = json.dumps(json.loads(row["nutriments"]), indent=2)[:1500]
            except Exception:
                pretty = row["nutriments"][:1500]
            nutr_text = tk.Text(grid, height=6, wrap="word",
                                font=MAC["mono"] + (10,),
                                bg=MAC["sidebar"], fg=MAC["text"],
                                relief="flat", borderwidth=0,
                                padx=8, pady=6)
            nutr_text.insert("1.0", pretty)
            nutr_text.configure(state="disabled")
            nutr_text.grid(row=r, column=1, sticky="ew", pady=(8, 0), padx=(0, 20))

        # Allergens / Ingredients expandable
        r2 = r + 1
        for field_name, field_key in [("Allergens", "allergens"), ("Ingredients", "ingredients")]:
            val = row.get(field_key)
            if val and val not in ("", "—"):
                tk.Label(grid, text=field_name, font=MAC["font"] + (11, "bold"),
                         fg=MAC["secondary"], bg=MAC["card"], anchor="e",
                         width=16).grid(row=r2, column=0, sticky="ne", padx=(0, 10), pady=(8, 0))
                tk.Label(grid, text=val[:300], font=MAC["font"] + (10,),
                         fg=MAC["text"], bg=MAC["card"], anchor="w",
                         wraplength=400, justify="left").grid(
                    row=r2, column=1, sticky="w", pady=(8, 0))
                r2 += 1

        # Buttons row
        btn_row = tk.Frame(outer, bg=MAC["card"])
        btn_row.pack(fill="x", pady=(16, 0))

        if row.get("image_url"):
            btn = self._mac_button(btn_row, "Open product image",
                                   lambda: webbrowser.open(row["image_url"]))
            btn.pack(side="left", padx=(0, 8))

        if self.on_refresh:
            btn = self._mac_button(btn_row, "Re-lookup",
                                   lambda: self._do_refresh())
            btn.pack(side="left", padx=(0, 8))

        self._mac_button(btn_row, "Close", self.destroy).pack(side="left")

        # Optional thumbnail
        img_label = tk.Label(outer, bg=MAC["card"])
        img_label.pack(pady=(12, 0))

        if row.get("image_url") and Image is not None:
            url = row["image_url"]
            def _show(data):
                if not self.winfo_exists():
                    return
                try:
                    img = Image.open(io.BytesIO(data))
                    img.thumbnail((200, 200))
                    photo = ImageTk.PhotoImage(img)
                    self._photo = photo
                    img_label.configure(image=photo, text="")
                except Exception:
                    pass
            def _fetch():
                try:
                    req = urllib.request.Request(
                        url, headers={"User-Agent": "BarcodeInventoryApp/1.0"})
                    data = urllib.request.urlopen(req, timeout=10).read()
                    self.after(0, lambda: _show(data))
                except Exception:
                    pass
            threading.Thread(target=_fetch, daemon=True).start()

        self.lift()
        self.focus_set()

    def _do_refresh(self):
        if self.on_refresh:
            self.on_refresh(self.row["upc"])
            self.destroy()

    @staticmethod
    def _mac_button(parent, text, command):
        """Create a macOS-style button."""
        btn = tk.Button(parent, text=text, command=command,
                        font=MAC["font"] + (11,),
                        bg=MAC["card"], fg=MAC["accent"],
                        activebackground=MAC["separator"],
                        activeforeground=MAC["accent"],
                        relief="flat", borderwidth=0,
                        padx=12, pady=4, cursor="hand2")
        btn.bind("<Enter>", lambda e: btn.configure(bg=MAC["separator"]))
        btn.bind("<Leave>", lambda e: btn.configure(bg=MAC["card"]))
        return btn


# ── Main app ─────────────────────────────────────────────────────────

class ScannerApp:
    def __init__(self, root: tk.Tk, db_path=None, registry=None,
                 label=None):
        self.root = root
        self.registry = registry or DatabaseRegistry()
        self._generation = 0  # bumped on database switch; guards lookups
        if db_path is not None:
            self.db = self.registry.open_path(db_path)
            self.label = DatabaseRegistry.label_for_path(db_path)
        else:
            self.label = display_label(slugify(label)) if label else \
                display_label(DEFAULT_DATABASE_LABEL)
            self.db = self.registry.open(self.label)
        self.db_path = self.db.path
        self._results: queue.Queue = queue.Queue()
        self._inflight: dict[str, int] = {}
        self._buf: list[str] = []
        self._times: list[float] = []
        self._last_scan = (None, 0.0)
        self._build_ui()
        self.root.bind_all("<Key>", self._on_global_key)
        self.root.after(120, self._poll_results)
        self._refresh_db_choices()
        self.refresh_list()
        self._log(f"Ready. Database '{self.label}': {self.db_path}")
        self._log("Scan with the barcode reader, or type/paste a UPC "
                  "and press Enter.")
        self.scan_entry.focus_set()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = self.root
        root.title("Barcode Inventory")
        root.geometry("1060x740")
        root.minsize(800, 560)
        root.configure(bg=MAC["bg"])

        # ── Header ──
        header = tk.Frame(root, bg=MAC["bg"])
        header.pack(fill="x", padx=24, pady=(20, 0))

        tk.Label(header, text="Barcode Inventory", font=MAC["font"] + (22, "bold"),
                 fg=MAC["text"], bg=MAC["bg"]).pack(side="left")
        tk.Label(header, text=f"{self.label}", font=MAC["font"] + (13,),
                 fg=MAC["secondary"], bg=MAC["bg"]).pack(side="left", padx=(14, 0))

        # Stats badge
        self.stats_var = tk.StringVar(value="0 products")
        stats_badge = tk.Label(header, textvariable=self.stats_var,
                               font=MAC["font"] + (11,), fg=MAC["secondary"],
                               bg=MAC["sidebar"], padx=10, pady=2)
        stats_badge.pack(side="right")

        # ── Toolbar ──
        toolbar = tk.Frame(root, bg=MAC["bg"])
        toolbar.pack(fill="x", padx=24, pady=(14, 0))

        # Database selector
        tk.Label(toolbar, text="Database:", font=MAC["font"] + (11,),
                 fg=MAC["secondary"], bg=MAC["bg"]).pack(side="left")
        self.db_var = tk.StringVar(value=self.label)
        self.db_combo = ttk.Combobox(toolbar, textvariable=self.db_var,
                                     state="readonly", width=22)
        self.db_combo.pack(side="left", padx=(6, 4))
        self.db_combo.bind("<<ComboboxSelected>>", self._on_db_select)

        new_db_btn = tk.Button(toolbar, text="+ New database",
                               command=self._new_database_ui,
                               font=MAC["font"] + (11,),
                               bg=MAC["card"], fg=MAC["accent"],
                               relief="flat", borderwidth=0,
                               padx=8, pady=2, cursor="hand2")
        new_db_btn.pack(side="left", padx=(4, 18))
        new_db_btn.bind("<Enter>", lambda e: new_db_btn.configure(bg=MAC["separator"]))
        new_db_btn.bind("<Leave>", lambda e: new_db_btn.configure(bg=MAC["card"]))

        # Action buttons
        actions = [
            ("↻ Re-lookup", self._refresh_selected),
            ("+1 Qty", lambda: self._adjust_qty(1)),
            ("−1 Qty", lambda: self._adjust_qty(-1)),
            ("⌫ Delete", self._delete_selected),
        ]
        for text, cmd in actions:
            btn = tk.Button(toolbar, text=text, command=cmd,
                            font=MAC["font"] + (11,),
                            bg=MAC["card"], fg=MAC["text"],
                            relief="flat", borderwidth=0,
                            padx=10, pady=2, cursor="hand2")
            btn.pack(side="left", padx=(0, 4))
            btn.bind("<Enter>", lambda e, b=btn: b.configure(bg=MAC["separator"]))
            btn.bind("<Leave>", lambda e, b=btn: b.configure(bg=MAC["card"]))

        # Export
        export_btn = tk.Button(toolbar, text="Export",
                               command=self._show_export_menu,
                               font=MAC["font"] + (11,),
                               bg=MAC["card"], fg=MAC["accent"],
                               relief="flat", borderwidth=0,
                               padx=10, pady=2, cursor="hand2")
        export_btn.pack(side="right")
        export_btn.bind("<Enter>", lambda e: export_btn.configure(bg=MAC["separator"]))
        export_btn.bind("<Leave>", lambda e: export_btn.configure(bg=MAC["card"]))

        # ── Separator ──
        ttk.Separator(root, orient="horizontal").pack(fill="x", padx=24, pady=(10, 0))

        # ── Scan entry ──
        scan_row = tk.Frame(root, bg=MAC["bg"])
        scan_row.pack(fill="x", padx=24, pady=(10, 0))

        tk.Label(scan_row, text="Scan or enter UPC/EAN:",
                 font=MAC["font"] + (12,), fg=MAC["text"],
                 bg=MAC["bg"]).pack(side="left")
        self.scan_entry = ttk.Entry(scan_row, width=28,
                                    font=MAC["font"] + (14,))
        self.scan_entry.pack(side="left", padx=8)
        self.scan_entry.bind("<Return>", self._manual_add)

        add_btn = tk.Button(scan_row, text="Add", command=self._manual_add,
                            font=MAC["font"] + (12,),
                            bg=MAC["accent"], fg="white",
                            relief="flat", borderwidth=0,
                            padx=14, pady=4, cursor="hand2")
        add_btn.pack(side="left")
        add_btn.bind("<Enter>", lambda e: add_btn.configure(bg=MAC["accent_hover"]))
        add_btn.bind("<Leave>", lambda e: add_btn.configure(bg=MAC["accent"]))

        hint = tk.Label(scan_row,
                        text="(Scanner bursts detected anywhere in the window)",
                        font=MAC["font"] + (10,), fg=MAC["tertiary"],
                        bg=MAC["bg"])
        hint.pack(side="left", padx=(12, 0))

        # ── Search row ──
        search_row = tk.Frame(root, bg=MAC["bg"])
        search_row.pack(fill="x", padx=24, pady=(8, 0))

        tk.Label(search_row, text="Search:",
                 font=MAC["font"] + (11,), fg=MAC["secondary"],
                 bg=MAC["bg"]).pack(side="left")
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.search_var,
                                      width=40, font=MAC["font"] + (12,))
        self.search_entry.pack(side="left", padx=6)
        self.search_var.trace_add("write", lambda *a: self.refresh_list())
        tk.Label(search_row,
                 text="(UPC, product, brand, category)",
                 font=MAC["font"] + (10,), fg=MAC["tertiary"],
                 bg=MAC["bg"]).pack(side="left", padx=(6, 0))

        # ── Product table ──
        table_frame = tk.Frame(root, bg=MAC["bg"])
        table_frame.pack(fill="both", expand=True, padx=24, pady=(10, 0))

        cols = ("upc", "title", "brand", "category", "size", "qty", "status")
        headings = ("UPC/EAN", "Product", "Brand", "Category", "Size", "Qty",
                    "Lookup")
        widths = (150, 320, 170, 200, 100, 55, 90)
        self.tree = ttk.Treeview(table_frame, columns=cols,
                                 show="headings", height=14, style="Treeview")
        for col, head, w in zip(cols, headings, widths):
            self.tree.heading(col, text=head)
            self.tree.column(col, width=w, anchor="w")
        self.tree.column("qty", anchor="center", width=55)
        self.tree.column("status", anchor="center", width=90)

        scroll = ttk.Scrollbar(table_frame, orient="vertical",
                               command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.show_selected_details())

        # Alternating row colors via tag
        self.tree.tag_configure("even", background=MAC["card"])
        self.tree.tag_configure("odd", background="#FAFAFA")

        # ── Scan log ──
        log_container = tk.Frame(root, bg=MAC["bg"])
        log_container.pack(fill="x", padx=24, pady=(10, 16))

        log_header = tk.Frame(log_container, bg=MAC["bg"])
        log_header.pack(fill="x")
        tk.Label(log_header, text="Activity Log",
                 font=MAC["font"] + (11, "bold"),
                 fg=MAC["text"], bg=MAC["bg"]).pack(side="left")
        clear_btn = tk.Button(log_header, text="Clear",
                              command=self._clear_log,
                              font=MAC["font"] + (10,),
                              bg=MAC["card"], fg=MAC["secondary"],
                              relief="flat", borderwidth=0,
                              padx=6, pady=0, cursor="hand2")
        clear_btn.pack(side="right")
        clear_btn.bind("<Enter>", lambda e: clear_btn.configure(bg=MAC["separator"]))
        clear_btn.bind("<Leave>", lambda e: clear_btn.configure(bg=MAC["card"]))

        self.log_text = tk.Text(log_container, height=7, wrap="word",
                                font=MAC["font"] + (11,),
                                bg=MAC["card"], fg=MAC["text"],
                                relief="flat", borderwidth=0,
                                padx=12, pady=8)
        self.log_text.pack(fill="both", expand=True, pady=(4, 0))

    # ------------------------------------------------------------------
    # Logging / stats / list
    # ------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def update_stats(self) -> None:
        s = self.db.stats()
        self.stats_var.set(
            f"{s['products']} products  ·  {s['identified']} identified  ·  "
            f"{s['units']} units on hand")

    def refresh_list(self, prefer_code: str | None = None) -> None:
        query = self.search_var.get() if hasattr(self, "search_var") else ""
        rows = self.db.search(query, limit=1000)
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for idx, r in enumerate(rows):
            tag = "even" if idx % 2 == 0 else "odd"
            self.tree.insert("", "end", iid=r["upc"], tags=(tag,), values=(
                r["upc"], r["title"] or "(unknown)", r["brand"],
                r["category"], r["size"], r["quantity_on_hand"],
                "✓ found" if r["lookup_status"] == "found" else "? unknown"))
        if prefer_code and self.tree.exists(prefer_code):
            self.tree.selection_set(prefer_code)
            self.tree.focus(prefer_code)
            self.tree.see(prefer_code)
        self.update_stats()

    def _selected_code(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    # ------------------------------------------------------------------
    # Labeled-database switching
    # ------------------------------------------------------------------
    def _refresh_db_choices(self) -> None:
        labels = self.registry.list_labels()
        if self.label not in labels:
            labels.append(self.label)
        self.db_combo.configure(values=sorted(set(labels)))

    def _switch_db(self, label: str) -> None:
        """Close the current database and open the labeled one."""
        new_label = display_label(slugify(label))
        if slugify(new_label) == slugify(self.label):
            self.db_var.set(self.label)
            return
        old_label = self.label
        self._generation += 1  # invalidate in-flight lookup results
        self._inflight.clear()
        self._results.queue.clear()
        self.db.close()
        self.db = self.registry.open(new_label)
        self.label = new_label
        self.db_path = self.db.path
        self.db_var.set(self.label)
        self._refresh_db_choices()
        self.root.title(f"Barcode Inventory — {self.label}")
        self.search_var.set("")
        self.refresh_list()
        self._log(f"Switched from '{old_label}' to '{self.label}': {self.db_path}")
        self.scan_entry.focus_set()

    def _on_db_select(self, event=None) -> None:
        self._switch_db(self.db_var.get())

    def _new_database_ui(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("New database")
        dialog.configure(bg=MAC["card"])
        dialog.geometry("400x180")
        dialog.resizable(False, False)

        tk.Label(dialog, text="New database label (e.g. an aisle):",
                 font=MAC["font"] + (12,), fg=MAC["text"],
                 bg=MAC["card"], anchor="w").pack(fill="x", padx=20, pady=(20, 6))
        entry_box = tk.Entry(dialog, font=MAC["font"] + (13,),
                             relief="solid", borderwidth=1,
                             padx=8, pady=4)
        entry_box.pack(fill="x", padx=20)

        result = {"label": None}

        def create():
            text = entry_box.get().strip()
            if not text:
                messagebox.showwarning("New database",
                                       "Enter a label first.", parent=dialog)
                return
            result["label"] = text
            dialog.destroy()

        btn_row = tk.Frame(dialog, bg=MAC["card"])
        btn_row.pack(fill="x", padx=20, pady=(14, 0))
        create_btn = tk.Button(btn_row, text="Create & switch",
                               command=create,
                               font=MAC["font"] + (11,),
                               bg=MAC["accent"], fg="white",
                               relief="flat", borderwidth=0,
                               padx=12, pady=4, cursor="hand2")
        create_btn.pack(side="right")
        create_btn.bind("<Enter>", lambda e: create_btn.configure(bg=MAC["accent_hover"]))
        create_btn.bind("<Leave>", lambda e: create_btn.configure(bg=MAC["accent"]))
        cancel_btn = tk.Button(btn_row, text="Cancel",
                               command=dialog.destroy,
                               font=MAC["font"] + (11,),
                               bg=MAC["card"], fg=MAC["secondary"],
                               relief="flat", borderwidth=0,
                               padx=12, pady=4, cursor="hand2")
        cancel_btn.pack(side="right", padx=(0, 6))
        cancel_btn.bind("<Enter>", lambda e: cancel_btn.configure(bg=MAC["separator"]))
        cancel_btn.bind("<Leave>", lambda e: cancel_btn.configure(bg=MAC["card"]))

        entry_box.bind("<Return>", lambda e: create())
        entry_box.focus_set()
        dialog.wait_window()
        if result["label"]:
            self._switch_db(result["label"])

    # ------------------------------------------------------------------
    # Scan handling
    # ------------------------------------------------------------------
    def _already_handled(self, code: str) -> bool:
        last_code, last_t = self._last_scan
        return code == last_code and (time.monotonic() - last_t) < 0.5

    def _handle_code(self, code: str) -> None:
        self._last_scan = (code, time.monotonic())
        self.process_scan(code)

    def _manual_add(self, event=None):
        code = normalize_code(self.scan_entry.get())
        if not code:
            return "break"
        self.scan_entry.delete(0, "end")
        if not self._already_handled(code):
            self._handle_code(code)
        return "break"

    def _on_global_key(self, event):
        """Detect keyboard-wedge bursts anywhere in the window."""
        if event.widget is getattr(self, "search_entry", None):
            return
        if event.widget is getattr(self, "db_combo", None):
            return
        if event.keysym in ("Return", "KP_Enter"):
            if len(self._buf) >= 8 and is_rapid_sequence(self._times):
                code = "".join(self._buf)
                self._buf, self._times = [], []
                try:
                    self.scan_entry.delete(0, "end")
                except Exception:
                    pass
                if not self._already_handled(code):
                    self._handle_code(code)
            else:
                self._buf, self._times = [], []
            return
        ch = event.char or ""
        if not ch:
            return
        if ch.isdigit():
            now = time.monotonic()
            if self._times and now - self._times[-1] > 1.0:
                self._buf, self._times = [], []
            self._buf.append(ch)
            self._times.append(now)
            if len(self._buf) > 24:
                self._buf = self._buf[-24:]
                self._times = self._times[-24:]
        elif ch.isalpha():
            # Letters end any burst accumulation -- including labels typed
            # into a dialog (e.g. "Canned Goods" contains no long digit run).
            self._buf, self._times = [], []

    def process_scan(self, code: str) -> None:
        """Record one scanned/entered code (GUI thread)."""
        code = normalize_code(code)
        if not code:
            return
        if not code.isdigit():
            self._log(f"Ignored non-numeric input: {code!r}")
            return
        if not is_valid_gtin(code):
            self._log(f"{code}: warning — GTIN check digit failed "
                      f"(possible mis-scan); recording anyway")

        existing = self.db.get(code)
        if existing and existing["lookup_status"] == "found":
            rec = self.db.record_scan(code, None, [], 1)
            self._log(f"{code}  {rec['title'] or '(no title)'}  "
                      f"[+1 → qty {rec['quantity_on_hand']}] already in database")
            self.refresh_list(prefer_code=code)
            return

        if code in self._inflight:
            self._inflight[code] += 1
            self._log(f"{code}: lookup already running (x{self._inflight[code]})")
            return

        self._inflight[code] = 1
        self._log(f"{code}: looking up product information online...")
        threading.Thread(
            target=self._lookup_worker,
            args=(code, self._generation), daemon=True).start()

    def _lookup_worker(self, code: str, generation: int = 0) -> None:
        try:
            info, hits = lookup_and_report(code)
        except Exception as exc:  # lookup_and_report swallows per-call errors
            info, hits = {"lookup_status": "not_found"}, []
            self._results.put((code, info, hits, str(exc), generation))
            return
        self._results.put((code, info, hits, "", generation))

    def _poll_results(self) -> None:
        try:
            while True:
                code, info, hits, err, generation = self._results.get_nowait()
                if generation != self._generation:
                    # Database was switched mid-lookup; drop the result
                    # rather than writing it into the wrong database.
                    self._inflight.pop(code, None)
                    continue
                delta = self._inflight.pop(code, 1)
                rec = self.db.record_scan(code, info, hits, delta)
                if info.get("lookup_status") == "found":
                    bits = [rec["title"] or "(no title)"]
                    if rec["brand"]:
                        bits.append(f"brand: {rec['brand']}")
                    if rec["size"]:
                        bits.append(f"size: {rec['size']}")
                    if rec["category"]:
                        bits.append(f"category: {rec['category']}")
                    self._log(f"{code}  " + " · ".join(bits) +
                              f"  [qty {rec['quantity_on_hand']}]")
                else:
                    self._log(f"{code}: no online match — saved as unknown "
                              f"[qty {rec['quantity_on_hand']}] (re-scan later to retry)")
                if err:
                    self._log(f"  lookup note: {err}")
                self.refresh_list(prefer_code=code)
        except queue.Empty:
            pass
        self.root.after(120, self._poll_results)

    # ------------------------------------------------------------------
    # Selected-row actions
    # ------------------------------------------------------------------
    def _adjust_qty(self, delta: int) -> None:
        code = self._selected_code()
        if not code:
            self._log("Select a product row first.")
            return
        row = self.db.get(code)
        new_qty = max(0, (row["quantity_on_hand"] if row else 0) + delta)
        self.db.set_quantity(code, new_qty)
        self._log(f"{code}: quantity set to {new_qty}")
        self.refresh_list(prefer_code=code)

    def _delete_selected(self) -> None:
        code = self._selected_code()
        if not code:
            self._log("Select a product row first.")
            return
        if messagebox.askyesno("Delete product",
                               f"Delete {code} from the inventory database?"):
            self.db.delete(code)
            self._log(f"{code}: deleted")
            self.refresh_list()

    def _refresh_selected(self) -> None:
        code = self._selected_code()
        if not code:
            self._log("Select a product row first.")
            return
        if code in self._inflight:
            self._log(f"{code}: lookup already running")
            return
        self._inflight[code] = 0  # refresh does not change quantity
        self._log(f"{code}: refreshing product information...")
        threading.Thread(
            target=self._lookup_worker,
            args=(code, self._generation), daemon=True).start()

    def _show_export_menu(self) -> None:
        """Show an export format picker."""
        menu = tk.Menu(self.root, tearoff=0, bg=MAC["card"], fg=MAC["text"],
                       font=MAC["font"] + (11,),
                       activebackground=MAC["accent"], activeforeground="white")
        menu.add_command(label="Export as CSV…",
                         command=lambda: self._export("csv"))
        menu.add_command(label="Export as JSON…",
                         command=lambda: self._export("json"))
        # Find the Export button and show menu below it
        try:
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            menu.grab_release()

    def _export(self, kind: str) -> None:
        rows = self.db.all_products()
        if not rows:
            self._log("Nothing to export - database is empty.")
            return
        stem = slugify(self.label) or "inventory"
        initial = f"{stem}.csv" if kind == "csv" else f"{stem}.json"
        path = filedialog.asksaveasfilename(
            title=f"Export inventory as {kind.upper()}", initialfile=initial,
            initialdir=str(Path(self.db_path).parent),
            defaultextension=f".{kind}",
            filetypes=[(f"{kind.upper()} file", f"*.{kind}")])
        if not path:
            return
        if kind == "csv":
            with open(path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(ALL_FIELDS),
                                        extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
        else:
            Path(path).write_text(
                json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        self._log(f"Exported {len(rows)} products to {path}")

    # ------------------------------------------------------------------
    # Details window
    # ------------------------------------------------------------------
    def show_selected_details(self) -> None:
        code = self._selected_code()
        if code:
            self.show_details(code)

    def show_details(self, code: str) -> None:
        row = self.db.get(code)
        if not row:
            return
        DetailPopover(self.root, row, on_refresh=self._refresh_code_async)

    def _refresh_code_async(self, code: str) -> None:
        if code in self._inflight:
            return
        self._inflight[code] = 0
        self._log(f"{code}: refreshing product information...")
        threading.Thread(
            target=self._lookup_worker,
            args=(code, self._generation), daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="Barcode inventory scanner (GUI)")
    parser.add_argument("--db", default=None,
                        help="SQLite database file path (overrides --label)")
    parser.add_argument("--label", default=None, metavar="NAME",
                        help="labeled database to open, e.g. one aisle per "
                             "label: --label \"Canned Goods\" (creates "
                             "databases/canned-goods.db if needed). "
                             "Default: the 'default' database.")
    args = parser.parse_args()
    if args.db and args.label:
        parser.error("--db and --label cannot be used together")
    root = tk.Tk()
    style = ttk.Style()
    setup_mac_style(style)

    if args.db:
        app = ScannerApp(root, db_path=args.db)
    elif args.label:
        app = ScannerApp(root, label=args.label)
    else:
        app = ScannerApp(root)
    root.title(f"Barcode Inventory — {app.label}")

    def on_close():
        try:
            app.db.close()
        finally:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()