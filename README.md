# Barcode Inventory Scanner

A local-first inventory app for a **standard wireless barcode reader**: scan
UPC/EAN codes, look up full product information online, and keep a per-aisle
SQLite inventory with quantity tracking. Comes with both a **Tkinter GUI**
(`scanner_app.py`) and a **terminal CLI** (`barcode_scanner.py`).

![Python](https://img.shields.io/badge/Python-3.10%2B-blue) ![GUI](https://img.shields.io/badge/GUI-Tkinter-macOS) ![DB](https://img.shields.io/badge/Storage-SQLite-lightgrey)

## Features

- **Works with any HID barcode scanner** — no drivers, no vendor SDK.
- **Product lookup** from two free, no-API-key sources (UPCitemdb + Open
  Food Facts), merged into one record.
- **Quantity tracking** — every re-scan increments `quantity_on_hand`.
- **Labeled databases** — one SQLite file per aisle/section/store, switchable
  from the GUI dropdown or with `--label` on the CLI.
- **GTIN validation** with check digits; invalid scans are warned about but
  still recorded.
- **Resilient lookups** — unknown codes are stored with
  `lookup_status = not_found` and can be re-looked-up later without losing
  counts.
- **Export** to CSV or JSON; search across UPC, title, brand and category.
- **Offline unit tests** for validation, scanner-burst detection and DB
  behaviour.

## How it works with a wireless scanner

Almost all wireless/USB barcode readers work in **HID (keyboard wedge)
mode**: pulling the trigger types the barcode digits exactly like a
keyboard, then sends **Enter**. No driver or special API is needed.

- **GUI** (`scanner_app.py`): macOS-inspired design with custom styling,
  scanner bursts detected by keystroke timing (digits arriving milliseconds
  apart, ending with Enter) anywhere in the window except the Search box.
  You can also type/paste a code into the entry box and press Enter. New
  products are looked up in a background thread while you keep scanning.
- **CLI** (`barcode_scanner.py`): keep the `UPC>` prompt focused and scan;
  each barcode arrives as one input line. Also supports one-shot and batch
  modes.

> **One-time scanner setup:** make sure the reader is in **HID/keyboard
> mode** with an **Enter/Return suffix** enabled (the factory defaults on
> most readers already do both). Pair it over Bluetooth/USB and the computer
> sees it as a keyboard.

## Requirements

- Python **3.10+** (3.14 tested)
- **No third-party packages required** (stdlib only: `tkinter`, `sqlite3`,
  `urllib`, …)
- Optional: **Pillow** — if installed, the details window shows a product
  thumbnail
- A display server for the GUI (the CLI runs headless)

## Installation

```bash
git clone https://github.com/Punkmaxxx/barcode-inventory.git
cd barcode-inventory
```

Nothing to install. (If you want image thumbnails: `pip install pillow`.)

## Usage

### GUI

```bash
python3 scanner_app.py                          # default database
python3 scanner_app.py --label "Canned Goods"   # one labeled database (aisle)
python3 scanner_app.py --db /path/to/my.db      # explicit file outside databases/
```

GUI highlights: macOS-inspired design with iOS color palette, custom
flat buttons with hover effects, alternating table rows, **Database:**
dropdown + **+ New database** dialog for switching labels, live search across
UPC/title/brand/category, double-click a row for a **popover details window**
(nutrition JSON, thumbnail, inline re-lookup), and action buttons for
**Re-lookup**, **Quantity +1/−1**, **Delete**, and **Export CSV/JSON** via
dropdown menu (the export filename follows the current label).

### CLI

```bash
# Interactive: scan at the prompt
python3 barcode_scanner.py [--label NAME | --db PATH]

# One-shot / batch
python3 barcode_scanner.py [--label NAME] 012000161155 036000291452

# Stats, search, export, all databases
python3 barcode_scanner.py --databases
python3 barcode_scanner.py --label Beverages --stats
python3 barcode_scanner.py --label Beverages --search water
python3 barcode_scanner.py --label Beverages --export beverages.csv   # or .json
```

Interactive commands: a bare UPC/EAN records a scan; also `list`, `stats`,
`search <text>`, `qty <code> <n>`, `delete <code>`, `refresh <code>`,
`export <file>`, `databases`, `new <label>`, `use <label>`, `help`, `quit`.

## Labeled databases (one per aisle)

Each label is its own SQLite file under `databases/`, named after the label:
`Canned Goods` → `databases/canned-goods.db`.

- **GUI**: pick a label from the **Database:** dropdown, or create one with
  **New database…**. A lookup already in flight when you switch is dropped
  rather than written into the wrong database.
- **CLI**: pass `--label "Canned Goods"` to any command, or use the
  interactive `new` / `use` / `databases` commands.
- `--db PATH` and `--label NAME` are mutually exclusive.
- With neither option, the `default` database is used: a legacy
  `inventory.db` next to the scripts is picked up automatically as
  "Default"; otherwise `databases/default.db` is created.

## Product information lookup

For each new (or previously unknown) code, two free sources are queried and
merged:

| Source | What it provides |
|---|---|
| [UPCitemdb](https://www.upcitemdb.com) (trial endpoint) | Title, brand, manufacturer, description, category, size, model, color, lowest/highest recorded price + currency, images |
| [Open Food Facts](https://world.openfoodfacts.org) | Name, brands, manufacturer place, categories, quantity/serving size, front image, allergens, ingredients, full nutriments JSON |

If neither source knows the code (or the network is down), the scan is still
saved with `lookup_status = not_found` and the quantity incremented.
Re-scan the item later (or use **Re-lookup selected**) and the details fill
in without losing your count.

## Database schema (`products` table, SQLite)

`upc` (PK) · `title` · `brand` · `manufacturer` · `description` ·
`category` · `size` · `model` · `color` · `image_url` · `lowest_price` ·
`highest_price` · `currency` · `serving_size` · `allergens` ·
`ingredients` · `nutriments` (JSON) · `lookup_status`
(`found`/`not_found`) · `lookup_sources` · `quantity_on_hand` ·
`last_scanned_at` · `created_at` · `updated_at`

## Project structure

| File | Purpose |
|---|---|
| `scanner_app.py` | Tkinter GUI: scanner-burst detection, product table, `DetailPopover` (macOS-style details popup), database switching, export |
| `barcode_scanner.py` | Terminal CLI: interactive scanning, one-shot mode, export/stats |
| `inventory_db.py` | SQLite layer + UPCitemdb/Open Food Facts lookup + GTIN validation |
| `test_inventory.py` | Offline unit tests (validation, burst detection, DB behaviour) |
| `databases/` | Labeled SQLite databases (created at runtime, git-ignored) |

## Tests

```bash
python3 -m unittest test_inventory -v   # also runs under pytest if installed
```

## Troubleshooting

- **Scans type into the wrong place (GUI)**: click the main window first; the
  Search box intentionally ignores scanner bursts.
- **Nothing happens when scanning**: check the reader sends an Enter suffix
  and is in HID mode; test it in a text editor first.
- **Lookup always says not found**: the free APIs are rate-limited and have
  partial coverage. Unknown items are kept and can be refreshed later.
- **No thumbnail in the details window**: install Pillow.

## Notes & limits

- Lookup coverage depends on the free APIs: grocery/food items are well
  covered by Open Food Facts, general retail by UPCitemdb.
- The UPCitemdb trial endpoint is rate-limited; heavy bulk scanning may hit
  limits. Unknown items are saved and can be refreshed later.
- For very heavy use, UPCitemdb offers keyed endpoints; add a key by
  changing `UPCITEMDB_URL` in `inventory_db.py`.

## License

No license file is included in this repository. All rights reserved by the
author unless a license is added.
