# HANDOFF.md

> Read this first if you are taking over this project. It captures the current
> state, how to run things, the traps, and what is worth doing next.

## Project at a glance

| | |
|---|---|
| **Name** | Barcode Inventory Scanner |
| **What it is** | Local-first inventory app: HID barcode scanner → product lookup → SQLite with quantities. Tkinter GUI + terminal CLI. |
| **Language** | Python 3.10+ (tested on 3.14), stdlib only (Pillow optional) |
| **Local path** | `/home/zoat/Public/sandbox/barcode-inventory` |
| **Remote** | https://github.com/Punkmaxxx/barcode-inventory (public, branch `main`) |
| **Owner** | Punkmaxxx |
| **Entry points** | `scanner_app.py` (GUI), `barcode_scanner.py` (CLI) |

## Current state (handoff snapshot)

- Working tree clean on `main`; README/HANDOFF updated.
- `python3 -m unittest test_inventory`: **20/20 tests pass**.
- No third-party dependencies are required; `databases/*.db` is git-ignored
  (runtime data stays local).
- **GUI overhaul** (2026-12-14) — macOS-inspired redesign:
  - `setup_mac_style()` — full ttk style system with iOS colors, custom font
    stack, button hover effects, alternating table rows
  - `DetailPopover` class — replaces the old details window with a proper
    macOS popover: card layout, status badge, two-column grid, monospace
    nutrition panel, inline re-lookup
  - Flat macOS-style buttons with hover/leave color transitions
  - Layout: large bold header, stats badge, export dropdown menu, clearable
    activity log

## Architecture

```
scanner (HID keyboard) ──▶ scanner_app.py (Tk GUI)  ─┐
                      └──▶ barcode_scanner.py (CLI) ─┴──▶ inventory_db.py ──▶ SQLite (databases/<label>.db)
                                                              │
                                                              └──▶ UPCitemdb + Open Food Facts (HTTP)
```

| File | Purpose |
|---|---|
| `inventory_db.py` | Core layer: `InventoryDB` (SQLite CRUD, scan recording, stats), `DatabaseRegistry` (labeled databases), `lookup_and_report` (UPCitemdb + Open Food Facts merge), GTIN validation (`is_valid_gtin`), `slugify`/`display_label` |
| `scanner_app.py` | Tkinter GUI: macOS-inspired styling (`setup_mac_style`), scanner-burst detection (`is_rapid_sequence`), product table with alternating rows, `DetailPopover` (macOS-style details popup with nutrition JSON and optional Pillow thumbnail), database dropdown, export dropdown menu |
| `barcode_scanner.py` | CLI: interactive prompt, one-shot/batch codes, `--stats`, `--search`, `--export`, `--databases`, `--label`, `--db` |
| `test_inventory.py` | Offline unit tests: GTIN validation, burst detection, DB behaviour, labeled databases |

## Runbook

```bash
cd /home/zoat/Public/sandbox/barcode-inventory

python3 scanner_app.py                              # GUI, default DB
python3 scanner_app.py --label "Canned Goods"        # GUI, one aisle

python3 barcode_scanner.py                           # CLI interactive
python3 barcode_scanner.py --label Beverages --stats
python3 barcode_scanner.py --label Beverages --search water
python3 barcode_scanner.py --label Beverages --export out.csv

python3 -m unittest test_inventory -v                # tests
```

## Key behaviours to preserve

- **Every scan increments `quantity_on_hand`**; re-scans of known products do
  no network lookup.
- Unknown code / network failure → row saved with `lookup_status =
  "not_found"`; a later refresh fills details **without resetting quantity**
  (tested in `test_late_lookup_fills_in_without_resetting_qty`).
- Empty lookup values must never overwrite existing data (tested).
- GTIN check digits are validated; invalid codes are warned about but still
  recorded.
- Labeled databases: one SQLite file per label under `databases/`; `--db` and
  `--label` are mutually exclusive; a legacy `inventory.db` is picked up as
  "Default".
- Switching databases in the GUI while a lookup is in flight must drop the
  result rather than write it into the wrong DB.

## Gotchas (important)

1. **HID keyboard-wedge scanner**: the reader must be in HID mode with an
   **Enter suffix**. In the GUI, bursts are recognised by keystroke timing
   (`is_rapid_sequence`, gap ≤ 80 ms) everywhere except the Search box.
2. **Free APIs are rate-limited** (UPCitemdb trial endpoint especially) and
   have partial coverage. Never treat "not found" as fatal.
3. **No third-party deps**: keep it stdlib-only unless the owner agrees.
   `tkinter` is required for the GUI.
4. **`databases/*.db` is git-ignored** — inventory data intentionally does
   not live in the repo.
5. **GUI needs a display**; the CLI is headless-friendly.
6. The sibling project `/home/zoat/Public/sandbox/barcode-scanner-android`
   is a separate Kotlin/Android app. Do not mix the two repos.
7. **Plain Tk widget constructor options**: `tk.Entry` does NOT accept
   `padx`/`pady` (raises `TclError: unknown option "-padx"`, which silently
   truncates a dialog build if it happens inside a button command). Put
   padding in the `.pack()`/`.grid()` call instead. `tk.Frame`, `tk.Label`,
   `tk.Button` do accept `padx`/`pady`; `ttk.*` widgets generally do not.

## Next steps / ideas

- Wait for the owner's planned additions; likely candidates:
  - richer lookup fallbacks / offline cache,
  - sync or import/export with the Android scanner,
  - price history or reorder thresholds,
  - better nutrition display.
- Add tests for `lookup_and_report` merging with mocked HTTP responses (the
  current tests are fully offline and cover DB/validation only).
- Consider a small `requirements-dev.txt` (pytest) if the owner wants it.

## Environment notes

- Dev machine: Linux (Ubuntu-based), user `zoat`, Python 3.14.
- The sandbox root `/home/zoat/Public/sandbox` has an `AGENTS.md` with
  workspace rules (Venice watcher) — respect it.
