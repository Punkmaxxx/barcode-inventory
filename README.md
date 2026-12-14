# Barcode Inventory Scanner

A Python app that logs product UPC/EAN codes from a **standard wireless
barcode reader**, looks up complete product and brand information online,
and stores everything in a local SQLite inventory database with quantity
tracking.

## How it works with a wireless scanner

Almost all standard wireless/USB barcode readers work in **HID (keyboard
wedge) mode**: when you pull the trigger, the scanner types the barcode
digits into the computer exactly like a keyboard, then (by default) sends
**Enter**. No driver or special API is needed.

Two ways to use it:

- **GUI (`scanner_app.py`)** — scanner bursts are detected by keystroke
  timing (digits arriving a few ms apart, ending with Enter) anywhere in
  the window — except the Search box, so you can still type searches. You
  can also click the entry box, type/paste a code, and press Enter. Each
  scan of a new product triggers an online lookup in the background while
  you keep scanning.
- **CLI (`barcode_scanner.py`)** — keep the `UPC>` prompt focused and scan;
  each barcode arrives as one input line. Also supports one-shot mode and
  batch import from the command line.

> One-time scanner setup: make sure your reader is in **HID/keyboard
> mode** with a **Enter/Return suffix** enabled (most factory defaults
> already do both). Pair it with the computer over Bluetooth/USB and it
> behaves as a keyboard.

## Product information lookup

For each new (or previously unknown) code, the app queries two free,
no-API-key sources and merges the results:

| Source | What it provides |
|---|---|
| [UPCitemdb](https://www.upcitemdb.com) (trial endpoint) | Product title, brand, manufacturer, description, category, size, model, color, lowest/highest recorded price + currency, product images |
| [Open Food Facts](https://world.openfoodfacts.org) | Product name, brands, manufacturer place, categories, quantity/serving size, front image, allergens, ingredients, full nutriments JSON |

If neither source knows the code (or the network is down), the scan is
still saved with `lookup_status = not_found` and quantity incremented —
re-scan the item later (or use **Re-lookup selected**) and the details
fill in without losing your count.

Every scan increments `quantity_on_hand`. Re-scans of a known product are
instant (no network call). GTIN check digits are validated and mis-scans
are warned about (but still recorded).

## Labeled databases (one per aisle)

Databases are **labeled**, so you can keep a separate inventory per
grocery-store aisle (or per store, per section — any label you like). Each
label is its own SQLite file in the `databases/` folder next to the
scripts, named after the label: `Canned Goods` → `databases/canned-goods.db`.

- **GUI**: use the **Database:** dropdown next to the title to switch
  between labels, or **New database...** to create a new one (type any
  label, e.g. an aisle name). The status line and window title show the
  current database. A lookup already in flight when you switch is dropped
  rather than written into the wrong database.
- **CLI**: pass `--label "Canned Goods"` on any command (one-shot, `--stats`,
  `--search`, `--export`), or use the interactive `new <label>` /
  `use <label>` / `databases` commands. `--databases` prints every labeled
  database with its totals.

```bash
python3 barcode_scanner.py --label "Canned Goods" 012000161155   # scan into that aisle
python3 scanner_app.py --label "Aisle 5 - Dairy"                 # GUI on one aisle
python3 barcode_scanner.py --databases                           # all labels + totals
```

If both `--db PATH` and `--label NAME` are given, that's an error — use one
or the other. `--db PATH` still works for databases outside the labeled
folder. With neither option, the **`default`** database is used: a
pre-existing `inventory.db` next to the scripts (from the single-database
era) is picked up automatically as "Default"; otherwise
`databases/default.db` is created.

## Run it

Python 3.10+ (3.14 tested). No third-party packages required. Pillow is
optional — installed, the details window shows a product thumbnail.

```bash
cd barcode-inventory

# GUI (default database: the 'default' labeled database)
python3 scanner_app.py
python3 scanner_app.py --label "Canned Goods"      # one labeled database (aisle)
python3 scanner_app.py --db /path/to/my.db         # explicit file outside databases/

# CLI interactive (scan at the prompt)
python3 barcode_scanner.py [--label NAME | --db PATH]

# CLI one-shot / batch
python3 barcode_scanner.py [--label NAME] 012000161155 036000291452

# Stats, search, export, all databases
python3 barcode_scanner.py --databases
python3 barcode_scanner.py --label Beverages --stats
python3 barcode_scanner.py --label Beverages --search water
python3 barcode_scanner.py --label Beverages --export beverages.csv   # or .json
```

CLI interactive commands: a bare UPC/EAN records a scan; also `list`,
`stats`, `search <text>`, `qty <code> <n>`, `delete <code>`,
`refresh <code>`, `export <file>`, `databases`, `new <label>`,
`use <label>`, `help`, `quit`.

GUI: **Database:** dropdown + **New database...** for switching labels;
double-click a row for full details (including nutrition JSON and a
thumbnail); buttons for Re-lookup, Quantity +1/−1, Delete, Export
CSV/JSON (the export filename follows the current label); live search
across UPC, product, brand and category.

## Database schema (`products` table, SQLite)

`upc` (PK) · `title` · `brand` · `manufacturer` · `description` ·
`category` · `size` · `model` · `color` · `image_url` · `lowest_price` ·
`highest_price` · `currency` · `serving_size` · `allergens` ·
`ingredients` · `nutriments` (JSON) · `lookup_status` (`found`/`not_found`)
· `lookup_sources` · `quantity_on_hand` · `last_scanned_at` · `created_at`
· `updated_at`

## Files

| File | Purpose |
|---|---|
| `scanner_app.py` | Tkinter GUI: scanner-burst detection, table, details window, export |
| `barcode_scanner.py` | Terminal CLI: interactive scanning, one-shot mode, export/stats |
| `inventory_db.py` | SQLite layer + UPCitemdb/Open Food Facts lookup + GTIN validation |
| `test_inventory.py` | Offline unit tests (validation, burst detection, DB behaviour) |

## Tests

```bash
python3 -m unittest test_inventory -v   # (also runs under pytest if installed)
```

## Notes & limits

- Lookup availability depends on the free APIs' coverage; grocery/food
  items are well covered by Open Food Facts, general retail by UPCitemdb.
- The UPCitemdb "trial" endpoint is rate-limited by the provider; heavy
  bulk scanning may occasionally hit limits — unknown items are saved and
  can be refreshed later.
- For very heavy use, UPCitemdb offers keyed endpoints; add the key by
  changing `UPCITEMDB_URL` in `inventory_db.py`.
