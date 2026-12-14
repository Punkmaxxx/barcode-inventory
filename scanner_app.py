#!/usr/bin/env python3
"""Barcode Inventory Scanner (GUI).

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


def is_rapid_sequence(times, max_gap: float = 0.08) -> bool:
    """True when every keystroke followed the previous within max_gap
    seconds. Scanners type in ~1-20 ms bursts; humans are much slower."""
    if len(times) < 2:
        return False
    return all(b - a <= max_gap for a, b in zip(times, times[1:]))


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
        root.title("Barcode Inventory Scanner")
        root.geometry("980x700")
        root.minsize(760, 520)

        main = ttk.Frame(root, padding=12)
        main.pack(fill="both", expand=True)

        title_row = ttk.Frame(main)
        title_row.pack(fill="x")
        ttk.Label(title_row, text="Barcode Inventory",
                  font=("TkDefaultFont", 16, "bold")).pack(side="left")
        ttk.Label(title_row, text="Database:").pack(side="left", padx=(18, 4))
        self.db_var = tk.StringVar(value=self.label)
        self.db_combo = ttk.Combobox(title_row, textvariable=self.db_var,
                                     state="readonly", width=24)
        self.db_combo.pack(side="left")
        self.db_combo.bind("<<ComboboxSelected>>", self._on_db_select)
        ttk.Button(title_row, text="New database...",
                   command=self._new_database_ui).pack(side="left", padx=(6, 0))
        self.stats_var = tk.StringVar(value="0 products")
        ttk.Label(main, textvariable=self.stats_var).pack(anchor="w", pady=(2, 10))

        # Scan entry row -------------------------------------------------
        scan_row = ttk.Frame(main)
        scan_row.pack(fill="x", pady=(0, 4))
        ttk.Label(scan_row, text="Scan or enter UPC/EAN:").pack(side="left")
        self.scan_entry = ttk.Entry(scan_row, width=30,
                                    font=("TkDefaultFont", 12))
        self.scan_entry.pack(side="left", padx=8)
        self.scan_entry.bind("<Return>", self._manual_add)
        ttk.Button(scan_row, text="Add",
                   command=self._manual_add).pack(side="left")
        ttk.Label(main,
                  text="Point the wireless scanner and pull the trigger "
                       "(it must send Enter after each code), or type/paste "
                       "a code above and press Enter. Scanner bursts are "
                       "picked up anywhere in the window (except while "
                       "typing in Search).",
                  wraplength=900, justify="left").pack(anchor="w", pady=(0, 10))

        # Action buttons row --------------------------------------------
        btn_row = ttk.Frame(main)
        btn_row.pack(fill="x", pady=(0, 8))
        ttk.Button(btn_row, text="Re-lookup selected",
                   command=self._refresh_selected).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Quantity +1",
                   command=lambda: self._adjust_qty(1)).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Quantity -1",
                   command=lambda: self._adjust_qty(-1)).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Delete selected",
                   command=self._delete_selected).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Export CSV",
                   command=lambda: self._export("csv")).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text="Export JSON",
                   command=lambda: self._export("json")).pack(side="left")

        # Search row ------------------------------------------------------
        search_row = ttk.Frame(main)
        search_row.pack(fill="x", pady=(0, 6))
        ttk.Label(search_row, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(search_row, textvariable=self.search_var,
                                       width=46)
        self.search_entry.pack(side="left", padx=8)
        self.search_var.trace_add("write", lambda *a: self.refresh_list())
        ttk.Label(search_row,
                  text="(matches UPC, product, brand, category)").pack(side="left")

        # Product table ---------------------------------------------------
        table_frame = ttk.Frame(main)
        table_frame.pack(fill="both", expand=True)
        cols = ("upc", "title", "brand", "category", "size", "qty", "status")
        headings = ("UPC/EAN", "Product", "Brand", "Category", "Size", "Qty",
                    "Lookup")
        widths = (150, 300, 150, 190, 90, 50, 80)
        self.tree = ttk.Treeview(table_frame, columns=cols,
                                 show="headings", height=12)
        for col, head, w in zip(cols, headings, widths):
            self.tree.heading(col, text=head)
            self.tree.column(col, width=w, anchor="w")
        self.tree.column("qty", anchor="center", width=50)
        self.tree.column("status", anchor="center", width=80)
        scroll = ttk.Scrollbar(table_frame, orient="vertical",
                               command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.show_selected_details())

        # Scan log --------------------------------------------------------
        ttk.Label(main, text="Scan log").pack(anchor="w", pady=(10, 2))
        self.log_text = tk.Text(main, height=9, wrap="word", state="disabled")
        self.log_text.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    # Logging / stats / list
    # ------------------------------------------------------------------
    def _log(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def update_stats(self) -> None:
        s = self.db.stats()
        self.stats_var.set(
            f"Database '{self.label}'  |  {s['products']} products  |  "
            f"{s['identified']} identified online  |  {s['units']} units on hand")

    def refresh_list(self, prefer_code: str | None = None) -> None:
        query = self.search_var.get() if hasattr(self, "search_var") else ""
        rows = self.db.search(query, limit=1000)
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for r in rows:
            self.tree.insert("", "end", iid=r["upc"], values=(
                r["upc"], r["title"] or "(unknown)", r["brand"],
                r["category"], r["size"], r["quantity_on_hand"],
                "found" if r["lookup_status"] == "found" else "not found"))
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
        self.root.title(f"Barcode Inventory - {self.label}")
        self.search_var.set("")
        self.refresh_list()
        self._log(f"Switched from '{old_label}' to '{self.label}': {self.db_path}")
        self.scan_entry.focus_set()

    def _on_db_select(self, event=None) -> None:
        self._switch_db(self.db_var.get())

    def _new_database_ui(self) -> None:
        from tkinter import simpledialog  # local: only needed here
        dialog = tk.Toplevel(self.root)
        dialog.title("New labeled database")
        dialog.geometry("380x150")
        dialog.resizable(False, False)
        tk.Label(dialog, text="Label for the new database (e.g. an aisle):",
                 anchor="w").pack(fill="x", padx=12, pady=(12, 4))
        entry_box = tk.Entry(dialog)
        entry_box.pack(fill="x", padx=12)
        buttons = tk.Frame(dialog)
        buttons.pack(fill="x", padx=12, pady=10)
        result = {"label": None}

        def create():
            text = entry_box.get().strip()
            if not text:
                messagebox.showwarning("New database",
                                       "Enter a label first.", parent=dialog)
                return
            result["label"] = text
            dialog.destroy()

        tk.Button(buttons, text="Create & switch",
                  command=create).pack(side="right")
        tk.Button(buttons, text="Cancel",
                  command=dialog.destroy).pack(side="right", padx=(0, 6))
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
            self._log(f"{code}: warning - GTIN check digit failed "
                      f"(possible mis-scan); recording anyway")

        existing = self.db.get(code)
        if existing and existing["lookup_status"] == "found":
            rec = self.db.record_scan(code, None, [], 1)
            self._log(f"{code}  {rec['title'] or '(no title)'}  "
                      f"[+1 -> qty {rec['quantity_on_hand']}] already in database")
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
                    self._log(f"{code}  " + " | ".join(bits) +
                              f"  [qty {rec['quantity_on_hand']}]")
                else:
                    self._log(f"{code}: no online match found - saved as unknown "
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
        win = tk.Toplevel(self.root)
        win.title(f"{code} - product details")
        win.geometry("680x620")
        win.resizable(True, True)

        def fmt_price(key):
            val = row.get(key)
            if val is None or val == "":
                return "-"
            cur = row.get("currency") or ""
            try:
                return f"{cur} {float(val):,.2f}".strip()
            except (TypeError, ValueError):
                return str(val)

        fields = [
            ("UPC/EAN", row["upc"]),
            ("Product", row["title"] or "(unknown)"),
            ("Brand", row["brand"] or "-"),
            ("Manufacturer", row["manufacturer"] or "-"),
            ("Category", row["category"] or "-"),
            ("Size / quantity", row["size"] or "-"),
            ("Model", row["model"] or "-"),
            ("Color", row["color"] or "-"),
            ("Lowest price seen", fmt_price("lowest_price")),
            ("Highest price seen", fmt_price("highest_price")),
            ("Serving size", row["serving_size"] or "-"),
            ("Allergens", row["allergens"] or "-"),
            ("Ingredients", row["ingredients"] or "-"),
            ("Description", row["description"] or "-"),
            ("Image URL", row["image_url"] or "-"),
            ("Lookup status", row["lookup_status"]),
            ("Lookup sources", row["lookup_sources"] or "-"),
            ("Quantity on hand", str(row["quantity_on_hand"])),
            ("Last scanned", row["last_scanned_at"]),
            ("First added", row["created_at"]),
            ("Last updated", row["updated_at"]),
        ]
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        for i, (label, value) in enumerate(fields):
            ttk.Label(body, text=label, font=("TkDefaultFont", 10, "bold"),
                      width=20, anchor="e").grid(row=i, column=0, sticky="ne", padx=(0, 8), pady=1)
            ttk.Label(body, text=value, wraplength=470, justify="left").grid(
                row=i, column=1, sticky="w", pady=1)
        body.columnconfigure(1, weight=1)

        img_label = ttk.Label(body, text="")
        img_label.grid(row=len(fields), column=1, sticky="w", pady=(8, 0))

        if row["nutriments"]:
            r = len(fields) + 1
            ttk.Label(body, text="Nutrition (JSON)",
                      font=("TkDefaultFont", 10, "bold"), width=20,
                      anchor="e").grid(row=r, column=0, sticky="ne", padx=(0, 8), pady=(8, 0))
            try:
                pretty = json.dumps(json.loads(row["nutriments"]), indent=2)[:1500]
            except Exception:
                pretty = row["nutriments"][:1500]
            nutr = tk.Text(body, height=7, wrap="word")
            nutr.insert("1.0", pretty)
            nutr.configure(state="disabled")
            nutr.grid(row=r, column=1, sticky="ew", pady=(8, 0))

        btns = ttk.Frame(body)
        btns.grid(row=len(fields) + 2, column=1, sticky="w", pady=(10, 0))
        if row["image_url"]:
            ttk.Button(btns, text="Open product image",
                       command=lambda: webbrowser.open(row["image_url"])).pack(side="left", padx=(0, 8))
        ttk.Button(btns, text="Close", command=win.destroy).pack(side="left")

        # Optional thumbnail (needs pillow); fetched in a thread.
        if row["image_url"] and Image is not None:
            url = row["image_url"]

            def _show(data):
                if not win.winfo_exists():
                    return
                try:
                    img = Image.open(io.BytesIO(data))
                    img.thumbnail((220, 220))
                    photo = ImageTk.PhotoImage(img)
                    win._photo = photo  # keep a reference alive
                    img_label.configure(image=photo, text="")
                except Exception:
                    pass

            def _fetch():
                try:
                    req = urllib.request.Request(
                        url, headers={"User-Agent": "BarcodeInventoryApp/1.0"})
                    data = urllib.request.urlopen(req, timeout=10).read()
                    self.root.after(0, lambda: _show(data))
                except Exception:
                    pass

            threading.Thread(target=_fetch, daemon=True).start()

        win.lift()
        win.focus_set()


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
    if args.db:
        app = ScannerApp(root, db_path=args.db)
    elif args.label:
        app = ScannerApp(root, label=args.label)
    else:
        app = ScannerApp(root)
    root.title(f"Barcode Inventory - {app.label}")

    def on_close():
        try:
            app.db.close()
        finally:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()