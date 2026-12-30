# HANDOFF.md

> Read this first if you are taking over this project. It captures the current
> state, how to run things, the traps, and what is worth doing next.

## Unknown-product handoff quick add (2026-12-30 — latest)

- **No item-edit dialog, database choice first:** the Spoilage Tracker unknown-product dialog's **Open Barcode Inventory** action (`--add-upc UPC`) opens a compact **Add product to Barcode Inventory** dialog that starts with **Select database…** and keeps **Add product** disabled until an aisle database is chosen. Confirming adds the UPC as a quantity-0 placeholder with no product details, queues the online lookup automatically, switches to that database, and leaves the window on it with the new row visible (even if the lookup returns not found) so you can see whether it was found automatically. No manual edit/add form ever opens.
- **Permissions:** requires `canCreateProducts` and `canWriteInventory`; only writable accessible aisle databases are listed. Duplicate UPCs in the target database report it without adding another row.
- **Qt + Tk:** Qt uses `QuickAddProductDialog` (`quick_add_product_to_label`, `open_quick_add_for_upc`, back-compat `open_add_product_prefilled` alias); legacy Tk uses the same flow in a simple Toplevel and `--add-upc` launches it after the window opens. `Quick add:` activity log line.
- **Tests:** Tk inventory **185/185** (`xvfb-run`), Qt inventory **199/199** (new `test_quick_add_requires_database_selection_and_lands_on_chosen_db`, updated Tk quick-add test).

## Override cloud sync + local moves/deletes (2026-12-30)

- **Sync Data → Override cloud with local (push deletes & moves):** new sync mode (`cloud_sync.override_cloud_catalog` + `POST /api/sync/inventory/override`) makes the cloud D1 catalog match this computer: every local database/category/product row is written to cloud (including edits and quantities, reviving destination rows), cloud-only products and extra cloud databases are soft-deleted (moved sources / pruned items), and local outbox + sync state are rebuilt from the resulting cloud export (local rows receive the new cloud `rev`). Before writing, the desktop saves a JSON backup of the pre-override cloud export to `databases/backups/sync-override-cloud-<timestamp>.json`. Available in Qt (`SyncDataDialog`) and legacy Tk with a confirmation dialog, and reflected in `summarize_result`.
- **Moves & deletes no longer resurrect:** `CloudAgent.enqueue_move` omits `base_rev` for locally-owned rows (rev 0) so the server cannot reject the move on a stale guard, attaches the local destination product snapshot (server `handleMoveProduct` applies it after the move, preserving local edits), and a revision conflict on move retries once with `force: true` (destination-active conflicts still warn and point at Sync Data override). Additive pull/merge (`pull_cloud_additions`) skips cloud rows that still have a pending local `delete`/`move` outbox op, preventing immediate resurrection while the mutation flushes.
- **Tests:** Tk inventory **184/184** (`xvfb-run`), Qt inventory **199/199**, suiteqt **55/55**, web **168/168** (new `tests/sync-override.test.mjs`). Worker deployed **`9346c6f7-9e51-4dd9-8c2d-8ede5f01fe31`** (shell unchanged `spoiled-rotten-shell-v81`); live endpoint verified (unauth 401, authenticated empty override 200).

## Granular per-user permissions + inventory-add deep link (2026-12-30)

- **Permissions catalog + per-user toggles:** desktop `workflow_client.py` mirrors the Worker's 27-permission catalog with Admin / Manager / Staff / Read-only presets. Qt (`suiteqt/workflow_ui.py` copies) and Tk (`workflow_ui.py`) UserEditor show grouped checkboxes, reset toggles to role defaults on role change (+ Reset button), and submit `permissions` overrides. Desktop `_workflow_perm` falls back to the same presets for cached/offline identities. Enforced: `canCreateProducts` (manual add + new scanned UPCs), `canRemoveStock` (−1/bulk decrease/edit/inline quantity decrease), `canResetStock` (zeroing + Audit inventory override), `canEditProductMetadata` (details, category inline/bulk, discontinued, manually-populated, moves), `canImportData` (Populate from CoPOS); existing checks (delete products = `canDeleteInventory`, relookup, categories, databases, sync, audits, users) remain. Individual toggles override role presets in both directions (e.g. staff granted metadata edit, admin denied manage-users unless another manager-user remains).
- **Deep link `--add-upc UPC`:** Qt uses the streamlined database chooser/quick add and Tk does too (superseded later; no ManualAddDialog). Used by Spoilage Tracker's unknown-product dialog **Open Barcode Inventory** button.
- **Tests:** Tk inventory **180/180** (`xvfb-run`; slim **176/176**), Qt inventory **198/198** (new deep-link test + updated staff/manager metadata expectations), suiteqt **55/55**; web **167/167** (slim **119/119** after sync). Migration/web deploy live from spoilage-tracker side (Worker `40bb1189-c78f-40b9-b3b0-74cc0cb71089`, shell `spoiled-rotten-shell-v81`).

## Alphabetical database dropdowns (2026-12-29)

- **UI dropdown/menu order A–Z:** Qt (`inventory_qt/app.py`, `dq_ui.py`, `category_manage.py`, `copos_populate_qt.py`, `dialogs.py` except the Edit-databases reorder list) and Tk (`scanner_app.py`, `data_quality_ui.py`, `copos_populate_ui.py`) sort every database label list feeding dropdowns, menus, move/copy/populate/scope pickers case-insensitively (`sorted(..., key=str.casefold)`). Existing `order.json` saved order is still honored by the registry and the **Edit databases…** reorder dialog, but dropdown/menu display is always alphabetical. Web `/inventory/` database lists (`inventory.js`, `data_quality.js`, `copos_bridge.js`, `copos_app_source.js`, `users.js`, `sync.js`, `workflow.js`) query `ORDER BY label COLLATE NOCASE, slug`.
- **Tests:** Tk inventory **180/180** (`xvfb-run`), Qt inventory **197/197** (new `test_database_dropdown_is_sorted_alphabetically`; updated workflow dropdown expectation to `Dairy` before `Default`); web **163/163** (slim **115/115**, slim Qt **176/176** after sync).
## Duplicates: multi-select delete + aisle-first keeper (2026-12-29)

- **Qt + Tk Data quality → Duplicates multi-select:** the duplicates table now supports extended selection (Ctrl/Shift-click or drag). **Remove selected duplicates…** shows one confirmation listing the selected rows (first 20 plus a count) and deletes all selected copies in one batch, logging each `Data quality: removed duplicate …`, queuing cloud deletes for non-current databases, and reloading the report once. Single-selection actions (`Open product`, `Set keeper`, `Fill blank fields…`, `Move to aisle…`) stay enabled only for exactly one selected row; with multiple selected only removal is enabled. Existing single-row removal behavior/return shape is unchanged.
- **Keeper no longer assumes Default:** `data_quality.analyze_products` (Python) and `analyzeProducts` (web JS) now attach `keeper_slug` chosen by `choose_duplicate_keeper`: real aisle database over `default` first (Default is staging, even if it has more data/stock), then a stocked row, metadata completeness and quantity. Qt, Tk and web inventory duplicate tables use `keeper_slug` before the old row-0 fallback; manual **Set keeper** still overrides.
- **Tests:** Tk `test_inventory.py` **180/180** (`xvfb-run`; new `test_duplicate_keeper_prefers_aisle_over_default_even_when_default_has_more_data`), PySide6 `inventory_qt` **196/196** (new aisle-keeper + multi-row delete tests in `test_dq_ui.py`); spoilage web **163/163** (+ keeper test). No migration.

## Project at a glance

| | |
|---|---|
| **Name** | Barcode Inventory Scanner |
| **What it is** | Local-first inventory app: HID barcode scanner → product lookup → SQLite with quantities. PySide6 GUI (legacy Tk one-release escape hatch) + terminal CLI. |
| **Language** | Python 3.10+ (tested on 3.14); stdlib + PySide6 6.12 for the Qt UI (Pillow optional) |
| **Local path** | `/home/zoat/Public/sandbox/barcode-inventory` |
| **Remote** | https://github.com/Punkmaxxx/barcode-inventory (public, branch `main`) |
| **Owner** | Punkmaxxx |
| **Entry points** | `scanner_app.py` (GUI), `barcode_scanner.py` (CLI) |

## Local↔web parity wave (2026-12-28 — latest)

- **Desktop Qt:** Product ▾ gains **+1 Qty** / **−1 Qty** beside **Edit quantity in bulk…** (same selection + write permission gate; `_adjust_qty` preserves stock split/undo/activity/parity). Tests inventory Qt **194/194**; staging inventory **194/194**; slim override has the same actions.
- **Web `/inventory/`:** bulk category editing in search row (**Category:** select + **Bulk ▾ → Set category** list), **+ Add product…** manual add modal + `POST /api/inventory/products` (`handleCreateProduct`), **Populate from CoPOS…** under **Tools ▾** with desktop menu ordering, **Reset audit marks**; web tests **155/155** (includes new simulator parity tests). Worker **`10be5344-820d-4e05-87ce-04f721add868`**, shell **`spoiled-rotten-shell-v71`** (slim **`groceryslim-shell-v20`**); live marker verification and unauth route 401 checks completed; no D1 migration.

## PLU reference prefix cross-check (2026-12-28 — latest)

- **What changed:** Populate from CoPOS and every CoPOS database import now recognise scale-style zero-padded UPCs where the local barcode carries one trailing check/sequence digit after the CoPOS PLU: `000000800235 → 80023`, `000000506670 → 50667` (significant 4/6/8-digit forms drop the last digit; existing last-3–6-digit and full stripped candidates remain). Shared logic lives in `../copos-bridge/normalize.py` and is used by desktop Populate lookup (Tk `copos_populate_ui.py` + Qt `inventory_qt/copos_populate_qt.py`), bulk imports, counts compare/apply, daily movement and Amend CoPOS DB.
- **UI:** the Populate dialog note now reads **Matched via PLU cross-check (CoPOS PLU 80023)** instead of the old last-3–6-digits wording; `match_method` stays `plu_suffix` for compatibility.
- **Verified:** local desktop lookup from `../copos-sim/copos-sim.db` returns `80023 GEORGES MILL MILLSTONE WASH RIND` for `000000800235` and `50667 APRICOT RESERVES` for `000000506670`; web Worker **`c9226ff6-4e72-4fab-8264-5b3934b27915`**, shell **`spoiled-rotten-shell-v69`**; bridge tests **68/68** (+ integration 1 = 69), web **151/151**, copos-sim **43/43**.

## PySide6 desktop UI port-back (2026-12-24 — latest)

- **Negative stock exposed + top-10 movement preview (2026-12-27):** Barcode Inventory now stores and displays negative stock instead of clamping to 0, so daily movement over-sales/spoilage expose bad movement numbers. `inventory_db.set_quantity`/`update_fields`/`record_scan`, cloud push/pull/outbox (`cloud_agent.editable_payload` and scan/pull splits), web `/inventory/` PATCH/bulk/restore/sync APIs and modal/bulk inputs accept signed whole numbers (`shelf = qty`, `back = 0` when `qty < 0`, preserving `shelf + back = quantity_on_hand`). Web adds the **Negative (N)** quick-filter chip and red `.stock-negative` quantity cells; Qt adds **Negative (N)** chip, `status_display` `NEGATIVE`, red row coloring, `+1/-1` stepping from negative values, and signed `BulkQuantityDialog` spin range. CoPOS Bridge daily movement preview/apply now shows the **Movement preview — top 10 products** table (desktop Qt/Tk, web `#dailyTopWrap`, CLI) and reports exposed negative row counts. Tests: inventory Tk **179/179**, Qt **194/194**, web **139/139**, copos-bridge **65/65** + integration 1, bridge Qt **41/41**, staging **380/380**. Deployed live Worker **`ef350f38-e7fb-4fa7-8c5a-9686c5281629`**, shell **`spoiled-rotten-shell-v64`**.
- **Startup blank-table guard for saved quick filters (2026-12-27):** a persisted quick-filter chip (for example **Not found**) that matches zero rows in the selected aisle previously opened the local Barcode Inventory to an empty table with no obvious cause. On startup, if quick filters are active and the new list is empty, the window now clears the saved quick filters (and persisted `quick_filters`) and displays the aisle's products; startup with persisted filters that do match keeps behaving as before. Extended `test_window_state_search_and_sort_persist_with_settings` (temporary INI, no real settings touched) covers saved filter clearing and restored rows; cleared the user's stale `inventory\quick_filters=notfound` setting so Bread shows its 84 products again. Tests unchanged: inventory Qt **193/193**, Tk **179/179**.

- **Audit lost tags / Audit product catalog split + two-section Anomalies (2026-12-27):** the single catalog audit mode is now two mutually exclusive modes (both also mutually exclusive with Audit inventory) across desktop Qt, legacy Tk and web `/inventory/`. **Audit lost tags** marks known catalog items seen (qty unchanged), skips unknown UPCs with a pointer to product catalog mode, and highlights unscanned catalog items amber as missing tags; **Audit product catalog** ignores existing UPCs (qty unchanged), adds new UPCs once with qty 1 + queued lookup and green highlights. Marks are separated (`scanned` for lost tags, `new` for product catalog); live/offline scan replay carries the mode and only product-catalog audit requests send `audit:true` so server-side ignored races never mark a new item. Audit menu/toolbar has `Audit lost tags` / `Audit product catalog` / `Audit inventory` / `Anomalies`; the Qt/Tk/web **Anomalies** popup/dialog/modal is split into **Missing tags** and **New items** sections with separate counts, hints, tables and shared reset-marks. **Deployed live Worker `2e61563b-ffe0-417b-92f1-d94bf336e790`, shell `spoiled-rotten-shell-v62`** (`/api/health` 200, unauth inventory state 401). Tests: inventory Qt **193/193**, Tk **179/179**, web **130/130** (updated audit dialog/marks/live-mode assertions + UI parity split assertions), staging **379/379**.
- **Bulk quantity cloud sync batching + non-blocking manual Sync Data (2026-12-25):** bulk quantity edits on a linked desktop database queued thousands of one-per-product `qty` outbox ops and rewrote the outbox JSON for every row; the background agent flushed one HTTP PATCH at a time (~2/s, 2597 products = many minutes), and clicking **Sync Data → Run Sync** (`pause(wait=True)`) appeared to freeze at "Starting sync…" until that whole tick finished. Fixes: `SyncedInventoryDB.set_many_quantities` performs the local writes under one agent lock, skips rows already at the target quantity, and queues all edits with one `CloudAgent.enqueue_edits` outbox save; unchanged `set_quantity` values are no longer queued; `CloudAgent.flush_outbox` now coalesces the leading run of up to 40 distinct `qty` ops (same or different aisles) into one `POST /api/inventory/products/quantity-batch` request (falling back to individual PATCHes on older Workers), reports progress via `Cloud sync: syncing — N queued` status updates, and honors pause between batches so manual Sync Data proceeds promptly instead of waiting for the entire queue. Per-item `updated / unchanged / conflict / not_found / rejected` results keep per-field conflict adoption + non-conflicting safe-field retry, idempotent batch `op_id`, missing-row warnings and auth/network/fallback behavior; in-flight batch op ids are protected from outbox coalescing. Worker endpoint uses D1 batch selects/updates with CAS revision checks, per-field conflict metadata, batched edit history (last 20) and activity log rows; readonly 403, staff quantity-only allowed, max 60 items per request. Tests: inventory Tk **179/179** (3 new CloudAgent batch/pause/conflict tests), inventory Qt **193/193**, web **130/130**. Deployed Worker evolved through `4f9a7a94-d4f2-497c-bd94-5c3d8f812fce` to **`58c3cf28-d092-4de0-a042-3137425098d4`** (shell `spoiled-rotten-shell-v61`); live endpoint verified authenticated (400 empty batch / 200 per-item not_found probe), unauth 401. Restart the desktop app to apply.
- **Repository audit — stock parity hardening + test isolation (2026-12-26):** all four suiteqt copies now share the same `test_integration.py`/`port_ops.py` (audit-override test expects auto-reconciled spoilage lots and no fallback prompt; `auto_timer=False` + temp sync/mail/workflow config paths). Desktop inventory mirrors tracked Spoilage lots from Live Mode scans, undo history, manual add and CoPOS populate in addition to scans/qty/edit/bulk paths. Spoilage Qt `MainWindowTests` now passes temp sync-config/mail/workflow paths with `auto_timer=False` (it previously inherited the real `spoilage-sync.json` and auto-sync timer, leaking fixture Milk/Chips lots into production during GUI test runs); port_ops integration windows also disable auto timer. Production cleanup backed up and removed those fixture UPC lots/activity rows; 11 tracked Dairy UPCs reconciled to `3` units each (11 lots / 33 units local + D1, exact match with `inventory_products`), `spoilage-tracker-data` refreshed clean. Tests after audit: inventory Tk **179/179**, Qt **193/193**, suiteqt **54/54**; spoilage Tk **60/60**, Qt **53/53**, suiteqt **54/54**, web **130/130**; all four `suiteqt` directories byte-identical (modulo `__pycache__`).
- **Inventory override ↔ Spoilage Tracker stock parity (2026-12-26):** manual **Audit inventory → Override stock count** in Barcode Inventory desktop now updates Spoilage Tracker automatically instead of leaving its dated lots stale. `SpoilageStore.apply_inventory_override` (and `spoilage_bridge.apply_inventory_override` / `apply_inventory_overrides_many`) mirrors shelf/backstock/total into local `spoilage.db` lots while preserving expiry dates/notes: decreases consume earliest-expiring lots first (FIFO, preserving thrown-away counts), increases extend the latest-expiring lot in that location (or create a lot from the newest existing date), zero clears lots with sync tombstones, and untracked UPCs only get placeholder lots dated `9999-12-31` (note "Inventory override — verify expiration date") when the audit override asks for them. `inventory-override` spoilage history entries are undoable. Desktop stock changes from scans, qty +/−, inline quantity edits, product edits, bulk quantity and multi-select qty adjustments also mirror only already-tracked Spoilage UPCs; the local spoilage store is marked dirty and a background `spoilage_sync.cloud_sync_now(..., extra_payload={"skip_inventory_mirror": True})` pushes D1 lots without touching the inventory product twice. Qt and Tk Audit dialogs close directly once the spoilage store updates; the **Spoilage check needed / Open Spoilage Tracker check ↗** stage remains as the fallback when the local spoilage database is missing/unwritable. Worker `POST /api/sync/spoilage` honors `skip_inventory_mirror`; `spoilage_sync.cloud_sync_now` accepts `extra_payload`. Web `/inventory/` audit override PATCHes `reconcile_spoilage: true`; `src/stock_parity.js#reconcileSpoilageStockFromInventory` reconciles D1 `expirations` lots for browser-session audit overrides, scans, edits and bulk quantity changes (token-auth desktop calls skip the server mirror because desktop handles its own store). Live Worker **`58c3cf28-d092-4de0-a042-3137425098d4`**, shell `spoiled-rotten-shell-v61`; tests: inventory Tk **179/179**, Qt **193/193**, spoilage Tk **60/60**, web **130/130**.
- **Mobile inventory web layout constrained to phone width (2026-12-25):** long product titles in mobile cards were overflowing horizontally because the generic `body.is-mobile tbody td { overflow: visible !important }` rule beat the inventory card truncation rule; the 366px cards blew the layout viewport to ~707px, making text/menus spill into blank space and dialogs render at near-desktop width. `public/camera-scan.css` now forces `width/max-width:100%` + `overflow:hidden` containment on mobile tables/rows and `overflow:hidden !important; text-overflow:ellipsis !important` on inventory card cells (title/brand truncate cleanly), and `public/inventory/style.css` stacks/widens Data quality controls (`dq-controls label/select`) on mobile. Live verified at 390×844: `innerWidth=390`, `document.scrollWidth=390`, all 482 rows fit, every modal bottom-sheet is 390px wide, no visible/overflowing elements outside the viewport. Web tests **124/124** (new mobile containment assertion); Worker **`3cc689ae-cb53-413e-aa32-c190e86cc1b0`**, shell **`spoiled-rotten-shell-v60`**.
- **Bulk edit quantity (Product menu) (2026-12-25):** new **Product ▾ → Edit quantity in bulk…** action sets `quantity_on_hand` for all selected rows to one value via a `BulkQuantityDialog` numeric spin box (up/down counter 0–`MAX_QUANTITY`; prefilled when selected rows share one quantity). Apply always shows the extra confirmation `ask_bulk_quantity_confirm` ("Are you sure you want to change the quantity on hand to N for X selected products?", default No). Confirming uses `set_quantity` per row, preserves shelf/back split, undo history/activity log, workflow `canWriteInventory` + all-databases/read-only guards and keeps selection; new QSpinBox up/down arrow images (`arrow-up-{light,dark}.png`) and QSS spin-button styling make the counter visible in light/dark. Web `/inventory/` got the matching Product menu entry, modal number field (`min=0 max=100000000 step=1`), validation and `window.confirm` extra warning with **Deployed live Worker `aecfb6c8-2c3c-4d3e-8a26-6be3176bcdc0`, shell `spoiled-rotten-shell-v58`**. Tests: inventory Qt **192/192**, staging **378/378**, web **123/123**.
- **Manually populated products count as identified everywhere (2026-12-25):** header/status totals for single databases (`inventory_db.stats()` SQL), All databases (Qt + legacy Tk), diagnostics, Missing info completion, and web `/inventory/` (`recomputeStats`, Sync Data stats, server `/api/inventory/state` stats) now count a product as identified when `lookup_status='found'` **or** `manually_populated` is truthy; an unmarked not-found row remains unidentified and only appears under **Not found**. So the "identified" stat matches the Not found toggle/filter definition; SQL handles 0/1 and `'true'`/`'yes'`/`'on'` flag text. Tests: inventory Qt **191/191** (new stats assertion single + all-databases), Tk **176/176**, staging **377/377**, web **123/123** (server test).
- **One congruent dropdown arrow everywhere (2026-12-25):** shared `suiteqt/theme.py` now paints the dropdown triangle via `QComboBox::down-arrow` (so Database and Category selectors regain an arrow) and via `QPushButton/QToolButton::menu-indicator` with the native indicator hidden; `suiteqt/widgets.menu_button` strips literal `▾`/`▼` from labels (preventing the doubled arrows on Databases/Sync/Product/Tools/Categories/Audit/Columns/Bulk) and sets a `hasMenu` property for consistent right padding. Columns buttons set the same property. Bundled PNG arrow assets (`suiteqt/assets/arrow-down-{light,dark}.png`, 2× rendered, 10×6 in QSS) are referenced by both `::down-arrow` and `::menu-indicator` so actual triangles render on every platform (the earlier border-triangle QSS fell back to rectangles on some Linux styles). Applied to all four Qt apps + staging + slim overrides; verified screenshot: exactly one matching triangular arrow on Database, Category, and every menu button; light/dark palette-driven assets. Tests: suiteqt **54/54**, inventory Qt **190/190**, staging **376/376**.
- **Not found hidden/view toggle + unknown-last sorting (2026-12-25):** unknown products (`lookup_status` not `found`, `manually_populated=0`) are hidden from the normal inventory table and isolated via **Product ▾ → Show not found products (N)** (checkable) or the **Not found (N)** quick-filter chip; counts reflect the current search, state persists in `quick_filters`, Clear filters restores the normal view. In-flight scans and Audit catalog mode keep unknowns visible (new scan highlights intact); manual-populated rows count as normal; all-databases view supports the toggle. `sort_rows` groups unknown/no-info rows after identified rows in both directions so blank titles never top the sort. Tests: inventory Qt **190/190** (`TestNotFoundVisibility`, updated filter/UI tests), staging **376/376**, web **122/122** (same quick-filter toggle + unknown-last sort in `/inventory/`).
- **Lookup queue pill + online lookup default restored (2026-12-25):** the Qt header status strip now shows pending work as a prominent teal pill (`Lookup queue: <Database> — N pending`, or `Lookup queue: N pending (Dairy 1 · Default 2)` across aisles; hover tooltip lists each aisle's pending count), replacing the muted plain text, so re-lookup batches are visible again. The Qt CLI also defaults to the **online lookup chain** like the legacy Tk app; `--offline` disables network lookups and `--online` remains accepted for compatibility. Root cause of the missing queue on the 117-product `bulk.db` re-lookup (all attempted at 14:59:18–20 in ~2s with blank titles / offline stub): the Qt CLI defaulted to `offline_lookup_provider`, so jobs finished before the 120 ms UI poll timer ever painted the queue label. Tests: inventory Qt **190/190** (parser defaults + queue pill styling updated), staging **376/376**.
- **PLU suffix cross-check for zero-padded UPCs (2026-12-24):** Populate from CoPOS (desktop Qt/Tk + web `/inventory/`) and CoPOS Bridge lookup/import/amend now translate zero-padded PLU-style UPCs (5+ leading zeros) by checking the last 3–6 digits against CoPOS code/alt_code (`000000050128 → 50128 POTATO SALAD`, `000000050111 → 50111 TURKEY & BRIE SANDWICH`; `.PLU` forms included). `match_method` is `plu_suffix`; the desktop and web Populate dialogs show **Matched via PLU suffix cross-check (last 3–6 digits)**; bulk/amend matching keeps already-identified rows safe and skips ambiguous suffix collisions. Production lookup verified live (`000000050128` → matched / `plu_suffix` / POTATO SALAD); Web Worker **`8edeae1f-91ce-469e-a2e0-4b45f20a9e5c`**, shell **v55**. Tests: bridge **58/58 + integration 1 = 59**, web **122/122**, sim **43/43**, inventory Qt **190/190** / Tk **176/176**.
- **Modern-minimal Graphite + Teal UI refresh (2026-12-24):** replaced the
  macOS/iOS look across all local Qt apps via shared `suiteqt/theme.py`:
  neutral graphite/slate surfaces + restrained teal accent, semantic status
  colours only, flat 1px cards with 8px radius, 6px controls/pills, clean
  regular-weight controls (primary 500, KPI values 600), compact combobox
  drop-down styling, and a paletted color-scheme hint so native OS title bars
  match light/dark app theme. Dialog action rows (`suiteqt.dialogs.button_row`)
  now wrap via `FlowLayout` (left/right/center aware); Barcode Inventory
  Product Details groups **Re-lookup / Image / GS1 lookup** with destructive
  **Delete product** on the tools row and right-aligns **Close / Save changes /
  Save & close** below. `suiteqt.ui_font`/`mono_font` accept an optional
  `weight`; status pills use medium weight. Legacy Tk UIs share the updated
  Graphite + Teal light palette and regular-weight buttons; CoPOS Sim keeps
  its deliberate blue-screen terminal skin. Tests: inventory Qt 189/189,
  suiteqt 54/54, spoilage Qt 53/53, bridge Qt 40/40, sim Qt 39/39, staging
  375/375.
- **Compact non-bold buttons (2026-12-24):** shared `suiteqt/theme.py` now
  sizes `QPushButton`/`QToolButton` explicitly at `0.84×` the active system
  font with weight 400 (primary 500), 4×9px padding and 6px radius so button
  labels fit their dialog/toolbar space; Product Details uses `Save && close`
  so Qt renders the literal `&` instead of a mnemonic underline. Verified
  screenshot: all seven Product Details action labels visible without clipping.
  Tests unchanged: inventory Qt 189, suiteqt 54, spoilage Qt 53, bridge Qt 40,
  sim Qt 39, staging **376/376**.
- **Bulk manually-populated context actions + scanner/lookup audit (2026-12-24):**
  Product ▾ and Bulk ▾ menus plus the product-table right-click menu now include
  **Mark manually populated** / **Clear manually populated** (bulk-friendly for
  one row or a multi-selection). Desktop Qt and legacy Tk both route through
  `update_fields` (undo history, activity log, conflict/CAS checks, cloud sync,
  exports), preserve `lookup_status` and quantity, and immediately restyle the
  `not-found` highlight; legacy Tk adds a `<Button-3>` tree context menu. Added
  a real keyboard-burst integration test (`QTest.keyClicks` on the focused table)
  proving HID bursts queue into the current aisle database's persisted FIFO
  queue, survive an aisle switch, and a focused scan-entry Enter still records
  exactly one row. Live probes verified all **7** desktop lookup providers
  (Open Food/Beauty/Pet/Products Facts, UPCitemdb, OpenGtinDB, Open Library);
  the web lookup chain (6 configured) verified 5 live providers (4 Open * Facts +
  UPCitemdb) and Open Library unit coverage. Tests: inventory Qt **190/190**,
  Tk **176/176**, suiteqt **54/54**, web **122/122** (including the zero-padded PLU suffix cross-check tests).
- **Details dialog simplification + external URL fix (2026-12-24):**
  `ProductDetailsDialog` and legacy `DetailPopover` now omit the **Allergens**,
  **Ingredients**, and **Nutrition (JSON)** inputs (`nutriments` validation
  removed from field collection; legacy values stay in the schema/exports/sync
  and are untouched when other edits save). The product image button is now
  labelled **Image** (Qt + Tk). Fixed `_handle_open_url`: GS1 lookup / product
  image / Data-quality GS1 Verified links no longer fall through to the
  Spoilage check deep-link callback; external URLs go to the injected URL
  opener or system browser, while `open_spoilage_check()` remains the only
  caller of `open_link_callback`. Web `/inventory/` product modal omits the
  same three fields. Tests: inventory Qt **190/190**, Tk **176/176**, suiteqt
  **54/54**, web **119/119** (`ui-parity.test.mjs` asserts the legacy modal
  inputs are gone).
- **GUI feature wave (#11/#16/#16a/#20)**: inventory toolbar converted from
  long button rows to compact dropdown sets (**Databases ▾ / Sync ▾ /
  Product ▾ / Tools ▾ / Categories ▾ / Audit ▾ / Columns ▾** + **Bulk ▾** on
  the search row) while retaining QAction-compatible attributes for callers;
  multi-select bulk actions (Export selected CSV/JSON, Mark/Clear
  discontinued, dynamic Set-category submenu, Move to, right-click menu);
  inline cell editing with `suiteqt.widgets.InlineEditDelegate` (double-click
  SRP/Cost/Qty validates via inventory_db; Details… stays for complex edits);
  shared Settings dialog (`suiteqt/preferences.py`, Help → Settings… / Ctrl+,)
  with light/dark/system theme, table font size, default aisle, auto-refresh
  interval, confirm-before-delete and auto-sync prefs; theme palettes/QSS swap
  in place. **Contrast/log polish:** dark-mode secondary/disabled text and
  pill/row-tint colors are brighter and registered for live light/dark swaps
  (`register_theme_variants`, dynamic tag tint lookup, QSS stat/pill
  objectNames); Activity Log collapses via Hide log / Show log (persisted
  `ui/inventory/log_collapsed`) while still recording. Tests:
  `inventory_qt` 188, `suiteqt` 53.
- **Compact toolbar**: discontinued flag lives only in the product edit dialog;
  main-screen qty `+1/-1` buttons were removed. Search, Category selector,
  Re-lookup, Delete and Bulk share one row; tool actions live in grouped
  dropdown menus.
- **Table UX + parity fixes**: status pills (inventory Status column),
  Columns menu (show/hide/reorder/reset with QSettings), sticky UPC column,
  Ctrl+C/copy context menu, non-blocking toasts, FlowLayout toolbar wrap,
  no Stretch headings / duplicate sort arrows, non-modal product Details
  with Enter/Ctrl+Enter save shortcuts, audit-dialog qty scanner burst +
  Enter confirm, default sibling spoilage store + automatic Spoilage check
  launch, table-focused scanner bursts, wipe cancels pending lookups,
  read-only Data quality view, Live Mode CoPOS populate, preserved sort on
  database switch. Tests: `inventory_qt` 179, `suiteqt` 40.
- **Qt-native workflow polish**: QSettings persistence of window geometry/state,
  last search, sort column/order, quick filters and recent databases; visible
  match counts; search/quick keyboard shortcuts (Ctrl+F/F5/Esc/F2/Delete/
  Ctrl+Z/Ctrl+E) with Help→Keyboard shortcuts; quick filter chips (Missing
  info / Low stock / Discontinued); unsaved-change guard on Details; Help→
  Health & diagnostics (copyable local report); sticky first-column overlay only
  after horizontal scrolling (no header/selection seam at offset 0); File→Recent databases. Tests:
  `inventory_qt` 183, `suiteqt` 45 (now 186 / 51 after the GUI feature wave).
- **Typography follows the desktop**: `suiteqt/theme.py` reads GNOME
  `font-name` / `monospace-font-name` / `text-scaling-factor` via `gsettings`
  and derives every QSS/inline font size from the effective base size (so a
  85% system text scale is respected). The inventory toolbar/status controls
  wrap onto separate rows so button labels are never clipped. Overrides:
  `SUITEQT_UI_FONT`, `SUITEQT_MONO_FONT`, `SUITEQT_FONT_PT`,
  `SUITEQT_FONT_SCALE`, `SUITEQT_DISABLE_SYSTEM_FONT`.
- **`scanner_app.py` launches the PySide6 (Qt 6 Widgets) UI by default** via
  `inventory_qt.app.main()`; the Tk module stays importable (`test_inventory.py`
  imports its classes/messagebox patches unchanged) and is the one-release
  escape hatch: `--legacy-tk`, `GROCERY_UI=tk` or `GROCERY_UI=tkinter`. If
  PySide6 cannot be imported the launcher prints a warning and falls back to Tk.
- **New layout:** `inventory_qt/` (`app.py`, `bridge.py`, `dialogs.py`,
  `models.py`, `cloud_ui.py`, `category_manage.py`, `copos_populate_qt.py`,
  `dq_ui.py`, `workflow_tools.py`, `prepare_demo.py`, `tests/`), shared
  `suiteqt/` (byte-identical across the four desktop repos: theme/models/
  widgets/tableview/layouts/scan/dialogs/workers/workflow_ui/upstream) +
  `suiteqt/tests/` (framework 27, workflow UI 14, cross-app integration 4 = 45). Upstream data/logic
  modules are untouched; `inventory_qt/bridge.py` still resolves local modules
  via `suiteqt.upstream` (`INVENTORY_REPO` / `SUITE_ROOT` overrides).
- **Parity gaps closed in this port-back:** toolbar **Move to:** bulk move
  (`MoveToDatabaseDialog` + `move_selected_to_database` local/Live Mode/cloud
  move enqueue/duplicate+unknown+all-view guards), **inline Category cell
  editor** (`InlineCategoryCombo` on single/double click, Escape cancels,
  commit through `set_category_for_code`) + multi-select quick category combo
  (`set_category_for_codes`, blank clears), local-mode **CloudAgent** wiring
  (`_init_cloud_agent` auto-enabled only for the default `databases/` registry
  when configured or `sync_background=True`, `SyncedInventoryDB` wrapper in
  `_open_label_db`, 200 ms event poll timer for log/status/refresh + header
  cloud status, `_stop_cloud_agent`, additive `_exit_cloud_merge` under
  `cloud_sync.merge_catalogs`), and data-quality apply cloud edit enqueue.
- **Defaults preserved:** default `databases/` registry, `cloud-sync.json`,
  `workflow-session.json` next to the scripts; no automatic demo seeding in
  `main()` (`ensure_demo_databases` remains available for explicit temp/demo
  folders; `prepare_demo.py` copies into git-ignored `data/`).
- **Tests (2026-12-24, all green):** legacy/data `test_inventory.py`
  **176/176** (`xvfb-run -a python3 -m unittest test_inventory -q`);
  `inventory_qt/tests` **190/190**; `suiteqt/tests` **54/54** (offscreen, temp
  synthetic data, no network, no real store data):
  `QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s inventory_qt/tests -q`
  and `… -s suiteqt/tests -q` (run with the PySide6 venv interpreter).
- **Remaining / next:** field sign-off then remove the Tk escape hatch and Tk
  UI modules; Linux `.deb` PySide6 runtime (`python3-pyside6.*` or vendored
  `PySide6-Essentials` + xcb/EGL libs) and data-root split; Windows PyInstaller
  onedir + per-user Inno Setup on Windows CI (no cross-compile). Web/D1
  behavior unchanged.

## Current snapshot (2026-12-23 — authoritative)

- Working tree clean and synced with GitHub `main`; `README.md`, `HANDOFF.md`, and sibling repo docs (`spoilage-tracker`, `spoilage-tracker-data`, `copos-bridge`, `copos-sim`) audited together.
- **MULTI-USER RULE (standing):** the entire system — inventory app, spoilage app, and shared D1 database — is meant for multiple employees at once. Every change must be safe for concurrent writes and timely refresh.
- **Production deployment:** Worker **`a984872a-46b5-4802-9dbb-f69bd5590a12`**, shell cache **`spoiled-rotten-shell-v53`** (web GUI audit fixes + report schedule reliability; supersedes `7f3d9122-6bc8-44d7-a115-c986cd55de22` / shell v52); D1 `spoilage-tracker-db` migrations `0001`–`0017` applied (`d1_migrations` 17 rows) plus `0019_spoilage_entry_notes.sql` and `0020_report_schedule.sql` applied via `d1 execute`; separate CoPOS D1 `copos-tracker-db` holds 18,511 items.
- **Production D1 state (post-audit cleanup 2026-12-23):** 24 databases (23 with active products; `default` empty), **5,095 active inventory products / 5,327 units**; data-quality summary **93 duplicate groups (186 rows)**, missing **vendor 1,297 / cost 253 / category 978**, **4 invalid GS1** codes; 6 user accounts; spoilage active rows 15 / 136 units. Local SQLite databases match cloud active totals exactly (24 files, 5,095 active products, 5,327 units). Current schema uses vendor/srp/cost/shelf_stock/back_stock/discontinued (legacy fields removed by `0008_product_fields.sql`).
- **Tests (all green 2026-12-23):** `test_inventory` **171/171** (Xvfb); web `npm test` **112/112**; desktop `test_spoilage` **57/57**; `copos-bridge` **55/55** (+ integration 1 = 56 total, clean under `-W error::ResourceWarning`); `copos-sim` **42/42**; all `public/**/*.js` and `public/sw.js` pass `node --check`. Shared desktop modules (`workflow_client.py`, `workflow_ui.py`, `price_batches_ui.py`, `category_changes_ui.py`) are byte-identical between this repo and `spoilage-tracker`.
- **Latest local/desktop + web parity changes:**
  - **Web GUI audit fixes + parity refresh (2026-12-23):** full desktop-browser GUI test pass against production fixed two cloud `/inventory/` bugs with desktop/local behavior unchanged: adding a category now immediately refreshes inline row category selects, and bulk **Move to** now updates source/destination database unit totals immediately (`trackMoved()`); regression test added to `spoilage-tracker/web/tests/inventory-columns.test.mjs`; three stale cloud stock-parity rows were corrected to zero so cloud matches local SQLite (5,095 products / 5,327 units across 24 databases); all production test artifacts were removed and the private snapshot refreshed. Local `databases/default.db` and `cloud-sync-state.json` were cleaned back to baseline. No runtime code changes were needed in this repo.
  - **Audit inventory Override stock count dialog + Spoilage check link (2026-12-22):** Audit inventory scanning now opens **Override stock count** and requires **Review override → Confirm override** (no 5s auto-save; Cancel/Escape/close/mode-off discard; next scan queued after confirmation). The dialog shows Barcode Inventory current → new shelf/backstock/total and Spoilage Tracker dated stock (web `GET /api/spoilage/stock?upc=...`, new `src/stock_parity.js` handler; desktop reads local sibling `spoilage-tracker/spoilage.db` via new `spoilage_bridge.py`). When new total ≠ dated spoilage total (or lookup unavailable), confirming saves the override and shows **Spoilage check needed** with a direct link: web opens `/spoilage/?inventory_check=UPC&shelf=S&backstock=B&total=N` (new tab desktop, same tab mobile) prefilled; desktop launches sibling `spoilage_app.py --inventory-check UPC --shelf S --backstock B --total N` (local GUI opens Inventory check with those location totals prefilled). Matching totals close without prompt. Web UI: `#inventoryAuditModal` title `Override stock count`, step frames `#inventoryAuditStepEntry/Confirm/Spoilage`, buttons `Review override (Enter)`, `Back`, `Cancel`, `Confirm override`, `Open Spoilage check ↗`, live dated stock line `#inventoryAuditSpoilageStock`; desktop `InventoryAuditDialog` same three stages and `spoilage_bridge.launch_spoilage_check`. Verified local browser: product stock 4/shelf 4/dated 4 → review 9 showed conflict (`4 → 9`, `+5 units`) and did not save until Confirm; after Confirm notice + D1 shelf 9/back 0/total 9 + spoilage prompt/link; direct link opened Spoilage check prefilled Shelf 9/Backstock 0/Total 9. Tests web **96/96**, spoilage **47/47**, inventory **171/171**; production Worker **`09e1e4a0-0491-4ecf-8518-f05171e9d2d6`**, shell **v48**, `/inventory/` + `/inventory/app.js` contain override markers, `/api/spoilage/stock` auth-gated 401 and returns dated totals with token.
  - **Spoilage Tracker inventory check updates Barcode Inventory stock (2026-12-22):** Spoilage Tracker inventory check now ends with a **Confirm this is all the stock** dialog and, on confirmation, mirrors shelf/backstock/total stock onto the matching Barcode Inventory product with absolute parity across checks, deliveries, edits, throws, deletes, undo and desktop cloud sync. Worker **`158c1603-1063-4e43-8e2c-2631793bf039`**, shell v47; web **95/95**, spoilage **46/46**, inventory **165/165**; no D1 migration and no changes needed in this repo's runtime code (local scanner SQLite files receive the same three stock fields directly from the spoilage desktop app; cloud changes arrive through the normal sync feed).
  - **Price batches** (0014): draft → manager/admin approval → scheduled effective date auto-apply (cron + lazy GET) or manual apply → rollback with previous snapshots/conflict skip; web and desktop shared UI/client; add-line **Auto-detect aisle (by UPC)** default on web + desktop first option, failed entries preserved, wrong-aisle errors name actual aisle (production UPC `812813025510` = Fruity Punch in dairy, cost 2.97).
  - **Category parity/approval** (web + desktop): header/web **Categories** modal and desktop Workflow… → **Categories…** (`category_changes_ui.py`), migration `0015_category_changes.sql`; request #1 `Bakery & Bread → Bread` approved by Zack and applied to 109 cloud products; responsive web audit layout with preserved form state and normalized/1-letter similar-name warnings.
  - **Multi-user workflow** (web + desktop shared client/UI): roles admin/manager/staff/readonly, per-aisle none/read/write/manage, **Finished tasks** filter/button + All tasks, `planogram_reset` labeled **Aisle reset**, Inbox unread default with Show read, mark-read route and finished/deleted-task auto-clear.
  - **Admin-only site access log:** migration `0016_site_access_log.sql` adds `site_access_log`; authenticated page loads logged server-side (`run_worker_first = true` in `web/wrangler.toml`, path → app label) and successful `/api/login` logs `login` events; `GET /api/admin/access-log?kind=all|access|changes&q=&limit=` requires a signed-in admin session (non-admin 403, sync token refused) and merges access events with global `activity_log` changes (tasks, notes, edits, imports, category/price batches; no-op `sync-add` rows hidden). Web header **Access log** admin button/tab (filters All/Site access/Changes + search + source tags) and desktop shared `workflow_ui.py` Access log admin tab + `workflow_client.access_log()`; tests `tests/access-log.test.mjs` and desktop test assertions; production verified admin UI (18 access / 282 changes at check, access-only 18, changes-only 300) and smoke rows removed.
  - **Populate from CoPOS…** (desktop inventory toolbar): lookup via `WorkflowClient.copos_lookup` → `POST /api/copos/bridge/lookup` (read-only `copos-tracker-db`), local fallback `../copos-sim/copos-sim.db` read-only through `../copos-bridge/translator.py` `lookup_copos_items` (or dialog checkbox). Per-field current vs CoPOS preview for Title/Brand/Vendor/Category/Size/SRP/Cost/Qty (Qty off default), checkbox + Keep existing/Fill empty only/Overwrite, target DB default current with per-item override (local mode; Live Mode restricted to current aisle). Apply uses existing `_save_product`/`update_fields` path (local undo history, cloud conflict checks, activity log; Qty preserves shelf/back split); staff limited to Qty, missing target rows rejected with scan hint. Tests: `copos_populate_ui.py` helpers + `TestCoposPopulate` (3 tests; full suite 165/165), WorkflowClient payload; web endpoint tests `tests/copos-lookup.test.mjs` (web 89/89); production browser smoke against temporary DB verified fill + Qty overwrite → D1 row updated and temp DB/product/history/activity rows removed.
  - **Manually populated flag (edit dialog only):** `inventory_products.manually_populated` (D1 migration `0017_manually_populated.sql`; desktop auto-migrates SQLite). Checkbox in web product edit modal (`#pfManuallyPopulated`) and desktop `DetailPopover` after Discontinued; toggles preserve `lookup_status`, hide the automatic lookup highlight in main tables (web: no `level-notfound` background, neutral **Manual** status cell; desktop: Lookup column removed from the table, pale-yellow `not-found` row tag `#FFF8E1`/`#5C4A00` cleared while ticked and restored when unticked, **✎ Manually populated** badge in Details), and save through normal PATCH/update_fields (conflict base_fields, undo, activity log, cloud sync, exports). No table toggle; staff/readonly cannot toggle metadata. Tests: web `tests/manual-populated.test.mjs` + `tests/fields.test.mjs` (web 89/89); desktop `TestNotFoundHighlight` + `TestManualPopulatedGui` + flag DB/cloud-sync/undo tests (inventory 165/165); production browser smoke on temporary `__manual-smoke` DB verified both not_found and found rows flipped to Manual with no highlight, D1 flags and preserved lookup_status, then temp rows/history/activity/access-log smoke cleaned.
  - **Web inventory resizable columns (2026-12-22):** `/inventory/` header cells now have draggable `.col-resizer` handles; widths persist in `localStorage` (`inventory_column_widths_v1`), exact px table width while custom sizing is active, Product absorbs compact-column deltas, double-click resets a column; `.th-label` keeps resize handles through sorting re-renders, drag click guard prevents accidental sorts; shell **v46**; test `tests/inventory-columns.test.mjs`; web **89/89**. Production Worker **`0dd55c71-466a-4fc3-9e29-f1ba93097879`**; production `/inventory/app.js` and `/inventory/style.css` match local by SHA-256 and live page has 12 resize handles.
  - **Desktop table cleanup / category header clicks (2026-12-21):** removed the **Lookup** column from the desktop main table and All databases view (details dialog still shows lookup badge and **✎ Manually populated**). `_on_tree_click`/`_on_tree_double_click` require `identify_region(...)=="cell"`, so clicking the Category heading sorts (▲/▼), dragging the Category column separator resizes it, and neither opens the inline category dropdown; actual data-row category cell clicks still open the inline editor. Tests: new `TestTreeHeaderInteractions` (real Tk event sort + separator drag, no editor; data cell still opens editor), updated `TestManualPopulatedGui` (9 columns, no Lookup heading); inventory 165/165.
  - **Edit-dialog paste replacement + Workflow session refresh (2026-12-21):** `DetailPopover` Entry/Text widgets bind `<<Paste>>`, `<Control-v>`, `<Control-V>`, `<Shift-Insert>` to delete selected text before inserting clipboard text (normal cursor insert when no selection; Text multi-line included). Shared `workflow_ui.WorkflowWindow` calls `WorkflowClient.restore()` on construction and in `refresh_all()` when cached identity is not yet `signed_in`, updating identity/banners so valid cached session shows **Connected** not “offline / sign in required” (shared file copied byte-identically to spoilage-tracker). Tests: `TestDetailPopoverPaste` (Entry selection replace, no-selection insert, Text replace), `TestWorkflowWindowSessionRestore` (cached identity + restore -> main container + Connected); inventory 165/165, spoilage 39/39.
  - **Desktop edit-dialog Enter = Save & close (2026-12-21):** `DetailPopover` binds `<Return>` and `<KP_Enter>` on the dialog to `_save(close_after=True)` for single-line fields/checkboxes/comboboxes; multiline Text widgets keep plain Enter for newlines and bind `<Control-Return>`/`<Control-KP_Enter>` to save & close. Focused Tk buttons are left to their own activation. Tests: new `TestDetailPopoverEnterSave` (Return + KP_Enter save/close, Text newline stays open, Ctrl+Enter saves/closes); inventory 165/165.
  - **Compact desktop Populate from CoPOS dialog (2026-12-21):** reduced default geometry from 1080×760 → **960×510** (min 860×460), shortened labels/controls and moved Close into footer; UPC text box height 3→2; item tree height 14→5 with vertical scrollbar and grid split (left 450px pane and flexible right pane); table columns UPC 112 / Status 64 / Target DB 70 / Product 160 with compact status labels (`Not in DB`, `No CoPOS`); right field grid wraplength 128 and concise Mode labels (`Keep`, `Fill empty`, `Overwrite`), verified all widgets fit inside the fields frame without clipping; layout assertions added to `TestCoposPopulate` (165/165).
  - **Inventory web table:** sortable **SRP, Cost, Vendor** (Vendor after Cost), fixed compact widths — Status 84, UPC 118, Product flex, Brand 100, Category 138, **Size 92**, SRP 52, Cost 52, Vendor 76, Qty 44, Last scanned 104, Database 90; page max-width 1600; no horizontal overflow at 1280/1440; mobile cards hidden cells 2/9/11/12 with stock cell 10.
  - **CoPOS Bridge:** scope checkboxes drive the target dropdown (single target target-only; **Write selected databases** multi-writes matched rows and new items across checked DBs unless Do not create new items; no new DB creation); **Deselect all databases** clears scope; web Do not create new items defaults checked and unchecked Apply confirms **"Are you sure you want to write X new items?"**; desktop Create new items defaults off and confirms count; desktop Import tab source bar defaults to `barcode-inventory/databases` (sim DB fallback), showing 18 scopes. A mistaken 4-DB multi-write that created 71,280 rows was rolled back via D1 Time Travel to 4,191 active products; defaults/confirmation now prevent recurrence.
  - **Earlier retained layers:** data quality/enrichment previews, per-user last-10 multi-select undo, All databases view, move-to-database, category rename/delete, backup/Restore CLI+GUI and clean CoPOS adapter contract/fixtures.
- **Older dated notes below** are chronological development history; their counts, Worker IDs, shell caches, and superseded behavior (e.g., old import target/scope or Move-to-category wording) are historical unless confirmed above.

## Development history (newest-first historical notes; older counts/IDs superseded)

- Working tree clean on `main`; README/HANDOFF updated.
- **MULTI-USER RULE (standing):** the entire system — inventory app, spoilage
  app, and shared D1 database — is meant for multiple employees at once.
  Every change must be safe for concurrent writes and timely refresh.
- **Price batches layer (2026-12-20)** — staged SRP/Cost price-change
  workbench landed across web and desktop, intentionally operating only on the
  cloud inventory catalog (no CoPOS reads/writes yet; suitable for later
  `copos-bridge` translation/export). D1 migration `0014_price_batches.sql`
  adds `price_batches` (status draft/approved/scheduled/applied/rolled_back,
  effective_date, approval/apply/rollback attribution, rev/CAS) and
  `price_batch_lines` (aisle+UPC, product title snapshot, new/base/prev
  SRP+Cost, result/detail, per-line timestamps). Applied to production after a
  20 MB pre-0014 export; `d1_migrations` now has 14 rows. Manager/admin create
  drafts and add/remove lines on aisles they can write; admin approves, applies
  and rolls back. Approve with no date -> `approved`; future date -> `scheduled`;
  due scheduled batches auto-apply via the scheduled cron (`runScheduledTask` +
  `applyDuePriceBatches`) and lazily on price-batch GET, and manual apply is
  blocked before the effective date. Apply updates only entered SRP/Cost fields
  (other fields preserved, rev bump), snapshots previous values at apply time;
  rollback restores them unless a product changed since apply (that line is
  marked conflict/skipped). Desktop shared `price_batches_ui.py` + client
  methods + **Price batches…** button in WorkflowWindow; web shared
  `public/price-batches.js` + `.css` loaded on `/inventory/` and `/spoilage/`
  with header **Price batches** button (admin/manager only). Latest deployed
  Worker **`0dd55c71-466a-4fc3-9e29-f1ba93097879`**, shell cache
  `spoiled-rotten-shell-v46`; live read-only checks: `/api/price-batches`
  401 unauth / 200 admin (0 batches), web modal/new-draft form rendered, desktop
  PriceBatchesWindow logged in read-only showing 0 batches (no production
  writes). Tests: web **76/76** (+3 price-batch suites), inventory **165/165**,
  spoilage **39/39**, copos-bridge **48/48**, copos-sim **42/42**. UI fixes same day: price batch add-line auto-detect aisle (blank/auto db_slug) + helpful wrong-aisle error + preserved form inputs on web/desktop; Production UPC 812813025510 confirmed in dairy (Fruity Punch, cost 2.97). Desktop category approval parity added same day: shared
  `category_changes_ui.py` + WorkflowClient methods + WorkflowWindow
  **Categories…** button (audit/preview/submit/admin approve-reject; production
  read-only window verified; request #1 was already approved by Zack and applied
  to 109 cloud products). Next roadmap
  under the no-CoPOS-integration-yet constraint: replenishment/par suggestions
  from inventory+spoilage with CoPOS sales/movement adapter stubs, then
  analytics; keep pricing/drafts in the clean translation contract.
- **Multi-user workflow layer (2026-12-20)** — shared web + desktop
  workflow layer landed. D1 migration `0013_workflow.sql` adds `users.email`,
  `users.aisles_restricted`, `users.notify_email` and tables `user_aisles`,
  `workflow_tasks`, `workflow_notes`, `workflow_notifications` (applied to
  production `spoilage-tracker-db` after a pre-migration 20 MB export; all 13
  migration rows recorded in `d1_migrations`). Roles: **admin / manager /
  staff / readonly**; per-aisle levels none/read/write/manage with admin
  all-aisles and unrestricted legacy defaults. Desktop adds `workflow_client.py`
  (stdlib HTTP client, named-user sign-in cookies cached in git-ignored
  `workflow-session.json` mode 0600, never passwords; offline fallback
  identity) and `workflow_ui.py` (`WorkflowWindow` with Inbox, Tasks + notes/
  @mentions, Activity, admin Users/aisle editor; **Workflow…** header button).
  Barcode Inventory filters local DB choices around the signed-in/identity
  aisles, hides All Databases rows from hidden aisles, disables/blocks scans,
  edits, deletes, moves, relookups and undo on read-only/unassigned aisles,
  and enforces role tool permissions (DB/category/sync admin only). CLI/server
  permissions remain authoritative; local changes without a cached identity
  stay unrestricted/offline first. Web/HTTP endpoints verified locally:
  `/api/workflow/users|directory|tasks|notes|inbox`, per-aisle state/
  data-quality/activity/history/sync filtering, task CAS conflicts, claims,
  complete, @mentions and Brevo email (mocked). Latest deployed Worker
  **`0dd55c71-466a-4fc3-9e29-f1ba93097879`**, shell cache
  `spoiled-rotten-shell-v46`; finished-task visibility added (task filter/button
  **Finished tasks** / **All tasks**, UI status label `Finished`), task type
  `planogram_reset` now displays as **Aisle reset** in web/desktop forms and labels,
  and Inbox fixes: desktop shows unread only by default with a **Show read**
  checkbox, Mark read/all route now exists, and notifications tied to finished/
  deleted tasks clear automatically (server auto-marks them read); production
  read-only check confirmed a completed task appears under Finished tasks with
  its `completed by` metadata; earlier admin session showed all 18 aisles/6
  users). Tests: **inventory 165/165**, **web 73/73**
  (incl. in-memory D1 workflow suite), **spoilage 39/39**, **copos-bridge
  48/48**, **copos-sim 42/42**.
- **Data quality tools + clean CoPOS adapter contract quick wins (2026-12-20)** —
  new `data_quality.py` (pure report/preview core: duplicate UPCs across
  aisles, missing vendor/cost/category, GS1 check-digit/length validation,
  cross-aisle and external enrichment previews, fill-empty-only recheck) and
  `data_quality_ui.py` (`DataQualityDialog` tabs + `EnrichPreviewDialog`
  preview/apply; **Data quality…** button on the audit row; disabled/read-only
  in All databases view and Live Mode; explicit confirmed duplicate removal
  and move-to-aisle actions; keeper fill preview; desktop enrichment applies
  through `update_fields` history + per-DB cloud edit queue; existing values
  never overwritten). Web `/inventory/` has parity via
  `GET /api/inventory/data-quality`, `POST /api/inventory/enrich/preview`
  (cross-aisle or external lookup, fields/scope/targets, 50-UPC external cap;
  apply uses existing optimistic PATCH per row with empty-only recheck) and
  `Data quality…` modal/preview UI with same guided actions and confirmation.
  CoPOS adapter contract now lives in `copos-bridge/docs/ADAPTER_CONTRACT.md`
  + header templates + synthetic fixture packs + pre-write backup ledger /
  Restore CLI+GUI (owned by copos-bridge; linked from copos-sim &
  spoilage-tracker docs). Deployed Worker
  **`bc79f728-fd1c-460e-ab51-c56688b4357e`** (shell
  `spoiled-rotten-shell-v22`); production report verified via hermes-llm
  (`4,188 products across 17 active-product databases / 18 total DBs: 81
  duplicate groups, missing vendor 866 / cost 720 / category 842, 3 invalid
  GS1`) and read-only cross-aisle preview returned 1 proposal; UI report opened
  read-only. Tests: **inventory 143/143**, **web 69/69**, **spoilage 36/36**,
  **copos-bridge 48/48**. Other historical lines below retain earlier counts.
- **Multi-select Undo + All databases view + latest parity fixes (2026-12-20)** —
  Undo changes… now lists the last 10 edits per user/database and selects
  multiple entries (`selectmode="extended"` in desktop Treeview; newest-first
  undo via `undo_history_entries`, stopping at first conflict and reporting
  partial success). The Database dropdown has a read-only **All databases**
  view combining every active aisle DB with a Database column, combined stats,
  search/sort and combined CSV/JSON export; duplicate UPCs remain distinct by
  `slug::upc` row keys, and scan/edit/delete/move/undo/sync/audit controls are
  disabled until a specific DB is selected. Move to: now moves products to
  another aisle database (not category); web/laptop inventory row clicks only
  highlight, checkboxes are the sole multi-select trigger, phone cards show
  plain-text category, and the lookup queue sync endpoint clears cloud/local
  queues after desktop identification. Tests at that stage: **inventory 135/135**,
  **web 62/62**, **spoilage 36/36**; deployed Worker
  `28c346f4-b82c-4194-9f33-4fdfc20d71b1` (shell v21; superseded above) verified live, including
  authenticated production All databases view over 4,188 products. Older
  entries below are historical snapshots — where they say last 4 / Move to:
  category, the current behavior is last 10 + multi-select / Move to database.
- `python3 -m unittest test_inventory`: **165/165 tests pass** (and clean under
  `-W error::ResourceWarning` since 2026-12-18, after closing unclosed
  `HTTPError` response bodies in the provider 404 paths, `lookup_chain`'s
  exception handler, and `cloud_sync.py` HTTP errors).
- **Move to: category label (2026-12-20)** — renamed the multi-select
  category button/dialog to the requested **Move to:** wording (dialog title
  “Move to category”, `Move N selected product(s) to category:`, primary
  `Move selected`), logs/notices say `Moved … to category …`, and Manage
  categories delete refusal tells the user to reassign with `Move to:`. Works
  for one or many selected rows (category only on desktop; web modal also has
  optional discontinued status and a Leave category unchanged option for
  mixed selections). Shell cache bumped to `spoiled-rotten-shell-v19`; no D1
  migration. Deployed Worker
  **`c8922f61-c1fc-4129-a0d1-e90e0ca4c65e`** (supersedes
  `9973760b-a583-49fa-8e9c-af8df3bca6d3`); live `/inventory/` +
  `/inventory/app.js` contain `Move to:`/`Move to category`/`Move selected`,
  `/sw.js` shell v19, health 200 with security headers, unauth state 401.
  Xvfb GUI and local browser verified button text, modal, moving 4 selected
  products to `Chips & Crisps`, preserved selection and notice. Tests:
  **inventory 124/124**, **web 55/55**, **spoilage 35/35**.
- **Save & close on product edit dialogs (2026-12-20)** — desktop
  `DetailPopover` now has a primary **Save & close** button (`_save(close_after=True)`)
  beside **Save changes**; Save & close validates, saves, and destroys the
  dialog only after success (no-changes also closes; validation/save errors
  keep it open). Uses the same DetailPopover class for Local and Live Mode.
  Web `/inventory/` product modal has matching **Save changes** (stays open,
  updates `state.editing`/meta rev so a second edit uses the fresh baseline)
  and primary **Save & close** (form submit; Enter also saves & closes), with
  offline/conflict paths honoring close-versus-stay. Shell cache bumped to
  `spoiled-rotten-shell-v18`. Xvfb GUI verified button presence, Save changes
  staying open, Save & close saving+closing, invalid form staying open and
  no-changes closing; browser verified Save changes staying open with updated
  row/rev then Save & close saving+closing. Tests: **inventory 124/124**,
  **web 55/55**, **spoilage 35/35**.
- **Bulk actions + category management (2026-12-19)** — all multi-select
  actions now apply to the whole selection: `+1 Qty`/`−1 Qty`
  (`_adjust_qty`), quick category dropdown (`_set_category_for_codes`), quick
  discontinued checkbox, delete and re-lookup. New **Move to:** button (formerly
  Bulk category…) on the audit row opens a picker that assigns one category
  to every selected row (history recorded per row, selection preserved). New **Manage
  categories…** search-row dialog lists every registry + orphan category with
  cross-database product counts and supports rename/delete: rename updates all
  products in every local DB (base-class `InventoryDB.update_fields` so cloud
  propagation is one category op, not row floods) and handles orphan categories
  by registering the new label; delete refuses while products still use the
  category and otherwise removes it. `CategoryRegistry._load`/`list_categories`
  now treat `categories.json` as authoritative (built-in defaults can be
  renamed/deleted without reappearing), with `rename()`/`remove()` methods;
  `InventoryDB.products_in_category()`/`category_counts()` helpers added.
  `CloudAgent.enqueue_category_rename()`/`enqueue_category_delete()` queue
  `PATCH`/`DELETE /api/inventory/categories` ops with `ensure:true`; cloud
  pull applies category tombstones (removes local registry entries) as well as
  new categories. Web `/inventory/` got the matching endpoints and UI
  (`Move to:`, `+1 Qty`, `−1 Qty`, `Manage categories…`, including
  optional discontinued change on bulk category apply). Tests: **124/124**;
  desktop Xvfb GUI verification covered bulk qty, quick + bulk category
  dialogs, manage-categories dialog, cross-DB rename, delete refusal/removal,
  and audit-row fit (928px ≤ 1060px window).
- **Field feedback fixes (2026-12-19)** — desktop Barcode Inventory now has
  explicit extended multi-select with **⌫ Delete** removing every selected row
  in one action (confirmation shows the count; recent deletions remain
  individually undoable); `discontinued` (INTEGER 0/1) is added to
  `products`/`ALL_FIELDS`/`EDITABLE_FIELDS` with in-place migration for
  existing databases, `update_fields` validation (`yes/no/0/1`), history/undo
  (`Discontinued no → yes`), cloud sync outbox/import/export and `Sync Data`,
  a quick checkbox above the table for selected row(s), a details-window
  checkbox + badge, and a `DISCONTINUED ·` prefix in the Product column. Tests:
  `TestBulkDelete`, discontinued DB/migration/undo/cloud-sync tests →
  **121/121**. The web `/inventory/` app has the matching Discontinued flag
  (D1 migration `0011_discontinued.sql`), and the shared mobile camera overlay
  got its inline-video stacking fix for phones (see spoilage-tracker docs).
- **Per-user Undo changes… (2026-12-19)** — every database now has an
  `edit_history` table (`username`, `actor`, action/target/summary, before/after
  snapshots, changed-field map, timestamp; 20 rows kept per OS user, 4 shown
  in the new **Undo changes…** button on the audit row). `record_scan`,
  `update_fields`, `set_quantity`, and `delete` record only real user edits
  (automatic lookup enrichment pulls and cloud sync pulls pass `history=False`
  and never pollute history). Undoing a new-product scan removes it; undoing
  an edit restores changed fields only when their current values still match
  the recorded after-values; undoing a delete restores the full snapshot via
  `restore_product()`. `SyncedInventoryDB.restore_product` queues an explicit
  `restore` outbox op (`POST /api/inventory/products/:upc/restore?db=…`, which
  supersedes pending ops for that UPC) so cloud tombstones are resurrected;
  `CloudAgent` flush/pull/local-adoption writes use `history=False`. Copying a
  database clears the copied history; Clear database clears history; Live
  Mode shows a message that undo is a local-mode feature (web has its own).
  GUI: `UndoHistoryDialog` (Treeview listing When + Change, selectable, status
  line), Xvfb-verified fit (audit row 1012px wide, no overflow) and selective
  undo. Tests: `TestUndoHistory` (build/undo/conflict/per-user/cloud restore)
  plus `enqueue_restore` op test → **115/115**.
- **Product fields + stock split + audit highlights + mobile (2026-12-19)** —
  products now use `vendor` (renamed from `manufacturer`), numeric `srp` and
  `cost` (shown in the main table), and `shelf_stock`/`back_stock` replacing
  `lowest_price`/`serving_size`; `model`, `color`, `currency`, `highest_price`
  are removed. Opening a legacy DB makes a one-time
  `backups/<stem>-pre-fields.db` backup and migrates in place
  (`manufacturer`→`vendor`, old prices→`srp`, old qty→`shelf_stock`).
  Scans increment shelf stock; `set_quantity` preserves back stock and adjusts
  shelf so the split matches total. The details window shows a warning when
  `shelf_stock + back_stock != quantity_on_hand` (or invalid/negative stock)
  telling the user to recount. Audit catalog now marks newly added rows green
  (`audit-new`) and unscanned catalog rows amber (`audit-missing`), only in
  Audit catalog mode, and an **Anomalies** button opens a popup listing just
  those new/missing rows with a per-DB reset. Web `/inventory/` mirrors all of
  this and adds compact mobile cards plus a read-only scrollable mobile Table
  mode (view + heading sort only). Tests: `test_inventory` **111/111**.
- **Code audit hardening (2026-12-19)** — `set_quantity` now sends `shelf_stock`
  and `back_stock` with `quantity_on_hand` so cloud and local totals always
  match; quantities are capped at 100,000,000 and non-numeric/oversized input
  is rejected cleanly (`set_quantity` and `update_fields`); `DetailPopover`
  opens/fetches product images only for `http:`/`https:` URLs; CSV exports
  neutralize formula-leading cells (`=`, `+`, `-`, `@`, tab/CR) via
  `csv_safe`; `test_inventory` added a quantity-bounds test (**111/111**).
- **Multi-select Re-lookup (2026-12-18)** — `_selected_codes()` returns every
  selected Treeview row in current on-screen order; `↻ Re-lookup` now queues
  **all** selected rows through the existing per-database FIFO lookup queue
  instead of only the first (logs `Queued N product(s) for re-lookup` and
  reports already-queued duplicates). `_queue_refresh()` returns bool and
  supports a quiet mode; Live Mode re-lookups now use the live worker queue
  with `action:"relookup"` items, `_live_relookup_codes` dedupe, and
  `relookup` result events (no blocking network on the Tk thread). Tests:
  `TestBulkRelookup` (screen-order selection, all rows queued, already-queued
  summary, empty-selection hint, live queue FIFO) → `test_inventory` 106/106
  at the time; **111/111 now** after the product-field, stock-warning,
  schema-migration and audit-hardening tests added 2026-12-19.
- **Sync Data + toolbar layout + multi-user hardening** (2026-12-17) —
  desktop toolbar now keeps database selector / `+ New database` /
  `Edit databases…` / **Sync Data** on the top row; `Audit catalog` and
  `Audit inventory` moved to a dedicated `self.audit_row` below the database
  selector (tested y: top 53, audit row 80; Sync Data right edge 619 < 1060).
  New `SyncDataDialog` (modal Toplevel; `queue.Queue` progress/done events
  polled by Tk `after(40ms)` — never call Tk from the worker thread) offers
  four modes: `merge` (default), `push`, `pull`, `wipe`; URL/token fields save
  to git-ignored `cloud-sync.json` (mode 0600; `cloud-sync.example.json`
  tracked; env overrides `BARCODE_SYNC_URL`/`BARCODE_SYNC_TOKEN`/
  `BARCODE_SYNC_CONFIG`). `cloud_sync.py` implements additive push
  (`POST /api/sync/inventory/add`, batches of 80; never overwrites existing
  cloud rows), pull (`GET /api/sync/inventory/export`; imports cloud-only rows
  via `InventoryDB.import_product(overwrite=False)`), `merge_catalogs` (push
  then pull), and `wipe_local_refresh` (backs up DB/order/categories into
  `databases/backups/sync-refresh-*`, replaces local DBs with cloud copy,
  removes extra local DBs, loads cloud categories). `InventoryDB` gained
  `import_product(rec, overwrite)` preserving all lookup metadata/timestamps;
  `InventoryDB.__init__` ensures parent dirs exist for fresh devices.
  Worker side (spoilage repo): export route returns active DBs/categories/
  products; additive route inserts only missing DBs/categories/(db_slug,upc)
  rows using `INSERT OR IGNORE`/`ON CONFLICT DO NOTHING`; scan endpoint
  rewritten to one atomic `INSERT ... ON CONFLICT DO UPDATE` (normal scans add
  quantity atomically; audit scans use conditional upsert with
  `WHERE deleted=1` and return ignored if an active row appeared concurrently).
  Production `SYNC_TOKEN` rotated and saved only in local
  `barcode-inventory/cloud-sync.json`; **never print/commit it**. Verified
  local API/race tests, desktop Xvfb `SYNC_DATA_GUI_OK`, live production
  additive push + fresh-device pull (temp DBs cleaned), 80/80 unit tests.
- **Live Mode + desktop conflicts + exit sync** (2026-12-17) — toolbar
  `Live Mode` toggle (`self.live_btn`, green `Live Mode: ON`, title suffix
  `LIVE MODE`). OFF = local SQLite untouched; on app close (`prepare_close`
  from `main.on_close`) default registry (`<script>/databases`) runs a
  best-effort additive `cloud_sync.merge_catalogs` with a 4s thread join so
  local additions/cloud additions meet safely at exit. ON = build/refresh
  disposable `databases/live-mirror/` via `cloud_sync.live_refresh_mirror`,
  swap `self.registry` to the mirror, open `LiveInventoryDB` (subclass of
  InventoryDB whose `update_fields`/`set_quantity`/`delete` call
  `_live_update_fields`/`_live_set_quantity`/`_live_delete_product`), disable
  new/edit DB, Add category and Sync Data buttons. Live scans enqueue on
  `_live_q` and a daemon worker calls cloud `/api/inventory/scan`; known
  products increment atomically **without** `base_rev` (edits to unrelated
  fields elsewhere no longer block a scan), while brand-new UPCs still send
  `base_rev:0` so a concurrent first-add prompts; retry-on-network; results
  handled in `_poll_results`/`_poll_live_results`. `LiveConflictDialog` modal
  offers Keep existing data (default) vs Force this add/edit (retry
  `force:true` at latest rev) with alert text for edits/adds elsewhere; it
  now lists each conflicting field (yours/theirs/editor/time). Product edits
  send only changed fields plus `base_fields` baselines (per-field conflict
  detection), so edits to different fields merge; Keep keeps the other
  device's conflicting field(s) and still saves your non-conflicting fields,
  Force overwrites with your change. 30s background refresh
  (`_schedule_live_refresh`/`_start_live_refresh`, skipped while a modal/grab
  is open) updates mirror and UI; lookup-queued scans refresh in 3.5s.
  `InventoryDB` products schema now also has `rev`, `created_by`,
  `updated_by` (auto-ALTER for existing local DBs), `import_product` imports
  them,  and `replace_products(rows)` refreshes a mirror DB. Pending local
  lookup jobs carry `base_dir`/`label` so they finish against their original
  local registry even after entering Live Mode. `cloud_sync.CloudConfig`
  supports employee/operator label `operator` (`cloud-sync.json` `"operator"`
  or `BARCODE_SYNC_ACTOR`, sent as `X-Actor`) and machine label `device`
  (`"device"` or `BARCODE_SYNC_DEVICE`, defaults to hostname, sent as
  `X-Device`) and `_request_json` raises `CloudConflictError` on 409. The
  Worker records both in `activity_log` (`actor`/`device`).
  Live scratch Xvfb test `LIVE_MODE_DESKTOP_OK` covered enabling, mirror
  switch, live scan/attribution, scan Keep/Force conflicts, edit Keep/Force,
  absolute set_quantity, remote refresh, live delete, clean disable back to
  local untouched DB. Unit tests 80/80 (added mirror replace/rev attribution
  test). Production `cloud-sync.json` has `operator: Main Desktop`; never
  print/commit the file.
- **Background auto-pull + outbox adapter** (2026-12-18) — new `cloud_agent.py`
  (`CloudAgent`, `SyncedInventoryDB`, `editable_payload`, `rows_match`) runs
  one daemon thread in default local mode when `cloud-sync.json` is
  configured and the registry is the default `databases/` dir (constructor
  `sync_background=True` forces it for tests/temp registries; `--db` stays
  offline). Every ~30 s (`BARCODE_SYNC_INTERVAL` / `sync_interval` override;
  0.6 s wake debounce after local mutations): (1) **pull**
  `GET /api/sync/changes?since=rev` applied additive-locally — missing cloud
  databases (creates local DB file), categories (`CategoryRegistry.add`) and
  products (`import_product`) are added; cloud-tracked rows (local `rev` > 0)
  adopt newer cloud rows (`import_product(overwrite=True)`) when no outbox
  op is pending for that UPC; identical rows with `rev` == 0 are linked to
  the cloud rev (`update_cloud_meta`); divergent local-owned rows (`rev` == 0)
  are never overwritten and cloud tombstones only delete cloud-tracked rows.
  (2) **push** `POST /api/sync/inventory/add` uploads local databases,
  categories and missing product rows (batches of 80); pending scan deltas
  are subtracted from the pushed snapshot quantity so queued scan ops apply
  exactly once and queue the cloud lookup; audit-mode scans are excluded from
  push so the conditional audit scan creates the row (+queues lookup). A
  follow-up pull confirms inserted rows (`updated_at` + qty match) → sets
  local cloud rev and drops redundant queued PATCH ops (scan ops kept).
  (3) **outbox**: `SyncedInventoryDB` wraps the GUI's current local DB in
  `_open_label_db` (overrides `record_scan` when delta > 0, `update_fields`,
  `set_quantity`, `delete`) and appends idempotent ops to
  `databases/cloud-outbox.json` (state/cursor + cloud key index in
  `databases/cloud-sync-state.json`; both git-ignored under `databases/`).
  Replay uses existing endpoints: `POST /api/inventory/scan` (atomic delta,
  no `base_rev`), `PATCH/DELETE /api/inventory/products/:upc?db=`, `op_id`
  dedupe server-side. Repeated scans of the same UPC coalesce; delete
  supersedes pending scan/edit ops for that UPC; 5xx/network keeps ops with
  backoff across restarts; 401/403 keeps ops + auth-error status; 400/404
  drops with Activity Log warning (cloud-deleted DBs/slugs skipped, never
  revived). `X-Actor` operator from `cloud-sync.json` attributes desktop
  changes. `InventoryDB.update_cloud_meta()` records rev/attribution only.
  GUI: header `cloud_var`/`cloud_badge` (`Cloud sync: …`), agent events via
  `queue.Queue` polled by `_poll_cloud_events` (never Tk from worker),
  `refresh` events re-render table/db/category pickers; agent pauses from
  the Sync Data dialog worker thread (`_cloud_pause_for_manual(wait=True)`)
  and on Live Mode, resumes after manual/Live, and is stopped in
  `prepare_close` before exit merge. `wipe_local_refresh` calls
  `reset_sync_state_after_wipe()` (cursor/keys reset, outbox cleared).
  Tests: `TestCloudAgent` adds 10 offline tests using an in-memory
  `FakeCloud` (`test_inventory.py`) covering pull/add/refresh/tombstones,
  outbox scan/edit/qty/delete replay, scan-delta push accounting, offline
  persistence + lost-response `op_id` dedupe, two-agent concurrent scan →
  qty 2, audit race (one added / one ignored), delete superseding pending
  ops, pause + 401 keep, wipe state reset → **90/90**; xvfb GUI run against a
  loopback fake Worker verified pull into table, scan/edit/push outbox,
  lookup queueing, operator header and status badge (`CLOUD_AGENT_GUI_OK`).
  No Worker/D1 changes or deploy were needed (existing endpoints only).
- **Per-field conflicts + device labels + mocked-HTTP lookup tests**
  (2026-12-18) — `DetailPopover` now sends only changed fields plus
  `base_fields` (original values) and an optional `base_fields` kwarg to
  `on_save` (callbacks without it keep the old 2-arg contract). Sync
  backends record `base_fields` in queued PATCH ops. Worker API (spoilage
  repo, migration 0005 deployed) checks conflicts per supplied field against
  the client baseline: edits to different fields merge cleanly (response
  `notices` lists fields changed elsewhere since `base_rev`), same-field
  edits return 409 `conflicts:[{field,label,base_value,current_value,
  updated_by,updated_at}]` and per-field metadata `field_updates`. Keep
  existing keeps cloud values for conflicting fields and saves the other
  changed fields; Force overwrites. Desktop background outbox resolves
  conflicts by default: keeps cloud values for conflicting fields, adopts
  them locally, replays only safe fields (new op without baselines), logs
  Activity warning. Live Mode does the same interactively with per-field
  dialog lines. Scans of known products omit `base_rev` (atomic increment);
  new UPCs keep the `base_rev:0` creation race. Activity requests carry
  `X-Actor` (operator) + `X-Device` (device label; default hostname).
  Tests: `test_inventory` **101/101** — new `TestLookupHttpMocked` (mocked
  `urlopen` covers OFF/UPCitemdb/OpenGtinDB/OpenLibrary mapping, brand/
  measures/category normalization, first-hit order, 404 fallthrough,
  two-error stop, error-then-success, ISBN gate), `TestCloudDeviceConfig`
  (operator/device config + X-Device header), and background per-field
  conflict tests in `TestCloudAgent` (FakeCloud now implements `base_fields`
  conflicts). JS tests for `web/src` lookup/fields/outbox live in the
  spoilage-tracker repo (`npm test`, 22 tests then, 33 now); they surfaced and fixed JS↔
  Python drift: `gtin14("")`/last-14-digits, English-measure canonicalization
  + mg conversion, OFF `manufacturer`/`image_front_url`. Production Worker
  `1de27f80-f80f-4aec-b0e8-bd50d4271b31` + D1 migration 0005 applied.
- **Category inference on import** (2026-12-15) — `infer_category(raw_category,
  title, brand, description)` in inventory_db.py: exact preset match on the
  raw provider category (incl. per ">" segment) → rulebook scored across
  title / raw category / brand (lowest rule index wins; title > category >
  brand on ties) → description fallback → "" when nothing confident.
  `lookup_chain` now sets `info["category"] = infer_category(...)` on every
  hit. ~60 ordered keyword rules (`_RULES` / `_CATEGORY_RULE_RES`); false
  hits guarded: "beverages" removed (OFF breadcrumbs "Food, Beverages &
  Tobacco"), frozen rules exclude `(?<!fresh & )(?<!fresh and )` before
  `frozen`, `(?<!pretzel )` before `crisps`, `(?<!dr )(?<!dr\. )` before
  `pepper`, `puffs?` excludes "pastry". Back-tested on pre-remap Chips
  backup: 143/149 reproduce the hand-assigned presets (6 ambiguous/misfiled
  rows differ).
- **Preset category dropdown** (2026-12-15) — `DEFAULT_CATEGORIES` (60
  alphabetized grocery categories) + `CategoryRegistry` (defaults merged
  with `databases/categories.json` extras; `add()` normalizes label via
  `normalize_category_label` and refuses duplicates case-insensitively) in
  inventory_db.py. Details form `category` field is a readonly
  ttk.Combobox (30 chars wide, 18 rows); `_add_category_ui` (search-row
  "＋ Add category") adds a preset; `_save_product` rejects non-preset
  categories; `lookup_chain` filters imported categories via
  `resolve_preset_category` (kept only on exact preset match, else "").
  Chips DB remapped 149 rows -> Chips & Crisps 106, Popcorn, Puffs &
  Pretzels 38, Cheese 2, Crackers 2, General Merchandise 1 (backup
  databases/backups/chips-cats-*.db).
- **Main-table category curation** (2026-12-16) — curate/amend categories
  without opening the edit screen. `ScannerApp` has an always-visible
  “Category for selected product” readonly Combobox (`table_cat_combo`,
  values `— No category —` + `CategoryRegistry.list_categories()`) kept in
  sync with the selected Treeview row via `<<TreeviewSelect>>` /
  `_on_tree_selection()`; choosing a value calls `_apply_category_from_table()`
  → `_set_category_for_code()` → `InventoryDB.update_fields(code,
  {"category": ...})`, logs the change, and refreshes preserving selection.
  Clicking any Category cell (`#4` from `identify_column`) also overlays an
  inline readonly Combobox directly on that cell
  (`_open_inline_category_editor()` via `tree.bbox(row, "category")`),
  saving on `<<ComboboxSelected>>`; double-click in the Category column is
  intercepted so it does not open `DetailPopover` (other columns still do).
  The global scanner-burst handler skips `table_cat_combo`, `refresh_list()`
  closes any inline editor first, and newly added categories refresh picker
  values. **Tk pitfalls fixed (2026-12-16 evening):** (1) keep the inline
  Combobox StringVar referenced on `self` (`_cat_editor_var`) — a local
  StringVar is garbage-collected after the method returns, blanking the
  Combobox and breaking selection (the top picker avoids this with
  `table_cat_var`); (2) don't close on raw `<FocusOut>` — posting the
  dropdown moves focus to the popdown list, so defer ~80ms and skip close
  while `ttk::combobox::PopdownWindow(...)` is mapped or focus is still the
  editor. Verified headlessly under Xvfb (real popdown post + item click)
  and with a `gc.collect()` regression test; 76/76 tests pass; commits
  `0858353` / `58b9ca7` (web table inline `<select>`) / follow-up fix commit.
- **Audit catalog mode** (2026-12-17) — toolbar button `Audit catalog`
  (`self.audit_btn`, `self.audit_mode`) toggles catalog-curation scanning
  via `_toggle_audit_mode()` / `_style_audit_button()` /
  `_update_window_title()` (active button text `Audit catalog: ON`, accent
  background, title suffix `AUDIT CATALOG`). `process_scan()` checks
  `self.db.get(code)` first when audit mode is on: any existing row (found or
  unknown) is logged as `audit catalog ignored` and returns immediately with
  no quantity change and no lookup; an unseen UPC falls through to the normal
  new-UPC path (placeholder `lookup_status='not_found'` qty 1 +
  `queue_lookup` / `_enqueue_lookup_job` for the current DB). Mode is NOT
  cleared by `_switch_db()`, so it persists across database switches/new
  databases, and new-UPC lookups use the same persistent per-database queue.
  Headless Xvfb test `test_audit_catalog_gui.py` verified ignore behavior,
  qty preservation, queue persistence across switch/new DB, and toggle-off
  normal increments. Web parity: `/inventory/` has `Audit catalog` button
  (`state.auditMode`, `audit:true` in scan API; server returns
  `audit:{ignored:true}` without mutation or `audit:{added:true}` for new
  UPCs; mode persists across DB switch and offline outbox).
- **Audit inventory mode** (2026-12-17) — second toolbar mode button
  `Audit inventory` (`self.inventory_audit_mode`, `self.inventory_audit_btn`,
  green active style text `Audit inventory: ON`, title suffix
  `AUDIT INVENTORY`), mutually exclusive with `audit_mode` in
  `_toggle_audit_mode` / `_toggle_inventory_audit_mode`.
  `InventoryAuditDialog` is a non-blocking modal Toplevel (grab_set) querying
  only `Units on hand` (prefilled current `quantity_on_hand`, selected); save
  calls `InventoryDB.set_quantity(code, value)` (absolute stock) on Enter,
  window close/Escape (auto-save valid value), or `AUTO_SAVE_MS=5000` timer.
  Scanner-next handling inside the focused Entry: widget `<KeyPress>` tracks
  rapid digit runs (<=80 ms gap, >=8 digits), snapshots the user's field value
  before the first digit, restores it when the burst is detected, collects the
  UPC, and on `<Return>` saves the current figure then calls
  `_handle_code(next_code)` to open the next popup. `process_scan()` in
  inventory mode skips unknown UPCs with a clear log and otherwise opens the
  popup; mode persists across `_switch_db()`; title/button update accordingly.
  Headless Xvfb test `test_audit_inventory_gui.py` verified Enter save, blank
  validation, real 5s auto-save, scan-next advance, unknown skip, toolbar fit
  (right edge 1008 < 1060), and mutual exclusivity. Web parity: `/inventory/`
  has the green `Audit inventory: ON` button, `#inventoryAuditModal`
  (prefilled input, 5s timer, burst-aware input keydown, PATCH absolute
  `quantity_on_hand` via existing product PATCH with `op_id`, offline outbox,
  unknown skip, mode persistence/exclusivity).
- **Brand normalization** (2026-12-15) — `normalize_brand(value)` in
  inventory_db.py runs on imported `brand` inside `lookup_chain()` (never on
  manual edits). Rules: collapse/trim whitespace + NBSP; curly → straight
  apostrophes; stray ` s` → `'s` ("Barbara s" → "Barbara's"); all-lower /
  ALL-CAPS words → Capitalized; short acronyms (`USA`, `SA/NV`, `P&G`,
  consonant-only ≤4 letters) stay upper; deliberate mixed-case
  (`LesserEvil`, `PopCorners`, `McDonald's`) kept; `QUESt` (caps + 1–2
  trailing lowercase) treated as caps typo → `Quest`; hyphen/slash compounds
  titled per part (`COCA-COLA` → `Coca-Cola`); connectors (of, and, the,
  for, with, in, on, at, to, a, an, by, from) lowercase except first word.
  Chips DB migrated: 26 brand rows rewritten (backup
  databases/backups/chips-brand-*.db). Near-duplicate wording variants
  (Kettle vs Kettle Brand, Mi Nina vs Mi Niña, My Dads Chips vs My Dad's
  Chips, Barbaras vs Barbara's, ...) left for a user decision.
- **GS1 assist + GPC category** (2026-12-15) — GS1's public Verified by GS1
  search is NOT automatable (Google reCAPTCHA + Terms; official API only via
  GS1 member orgs — verified 2026-12-15, don't try to scrape it). Helpers
  `gtin14(code)` (digits, left-padded to 14: UPC-A 850077328084 →
  00850077328084) and `gs1_verified_url(code)` in inventory_db.py feed a
  manual assist: detail popover button "GS1 lookup ↗" opens the results
  URL, not-found log lines include the link, CLI `--gs1 CODE` / `gs1 <code>`
  print it. New `gpc_category` column (TEXT, default '') in SCHEMA, TEXT_FIELDS,
  ALL_FIELDS, EDITABLE_FIELDS; `InventoryDB._migrate_columns()` ALTERs
  existing DBs on open; details form has "GS1 category (GPC)" entry; search
  matches it; export includes it; CLI found-line shows it when set.
- **Metric→English conversion on import** (2026-12-15) — `to_english_measures()`
  (+ `grams_to_imperial()` / `ml_to_floz()`) in inventory_db.py converts
  imported `size` / `serving_size` to US units inside `lookup_chain()` on a
  provider hit (`size` with `bare_grams=True` so OFF `serving_quantity`
  numbers like "28" become "1 oz"). Rules: oz = g/28.349523125 snapped to
  nearest 0.5 oz within 1.5% else 1 decimal; ≥16 oz → lb (snap 0.25 lb);
  ml → fl oz (1 decimal), ≥128 fl oz → gal; combined metric+English
  strings keep the normalised English value; already-English is
  idempotent. Only the lookup path converts — manual `update_fields` edits
  are preserved verbatim; `nutriments` (per-100 g facts) are never touched.
  The existing Chips database was migrated with the same rules (103 sizes,
  125 serving sizes; backup in databases/backups/).
- **Sortable table headings** (2026-12-15) — clicking a column heading in the
  product table sorts by that column (first click ascending ▲, click again
  descending ▼; switching columns starts ascending). `sort_rows()` in
  scanner_app.py handles the ordering (text columns case-insensitive,
  `qty` numeric, `status` by lookup_status); `refresh_list()` applies
  `self._sort_col` / `self._sort_desc` so the sort survives scans, edits
  and searches. Heading text carries the ▲/▼ indicator via
  `_update_heading_indicators()`; selection is kept across a re-sort.
- **Linear lookup chain + per-database persistent FIFO queue** (2026-12-17
  field-test fix; chain 2026-12-15) — `inventory_db.lookup_chain()` tries
  `PROVIDERS` in order (openfoodfacts → openbeautyfacts →
  openpetfoodfacts → openproductsfacts → upcitemdb → opengtindb →
  openlibrary) and the first hit wins; returns `(info, hits, had_error)`.
  Provider functions return `("found"|"not_found", fields)` and raise on
  network errors; the chain skips errors (had_error=True), stops early after
  two consecutive failures (connection down), and never waits on every host.
  The GUI runs lookups through a single `_queue_worker` thread consuming
  `_lookup_queue`; jobs are dicts `{"db": slug, "code": UPC, "cancelled":
  bool}` tracked in `self._pending_jobs[slug][code]`. **Every unknown/new
  scan is persisted immediately** via `db.record_scan(code,
  {"lookup_status": "not_found"}, [], 1)` + `db.queue_lookup(code)` so the
  UPC + quantity are in the database before the lookup finishes; results
  only enrich fields (`delta=0`) via `_apply_lookup_result(job, ...)`, which
  routes by `job["db"]` and opens non-current databases briefly when
  needed. `_switch_db()` no longer clears the queue / drops results (legacy
  `_generation`, `_inflight`, `_queued` are gone): old-database backlogs
  keep finishing while a new/other database starts its own queue.
  `pending_lookups` in each DB persists queue markers;
  `_resume_pending_lookups()` reloads unfinished jobs on startup; rename
  migrates pending jobs + rewrites `job["db"]`; delete/clear cancel that
  DB's jobs (`job["cancelled"]=True`) and delete/clear of a product removes
  its pending marker. `_update_queue_status()` shows per-database counts
  (`Lookup queue: Chips — 3 pending` or `Lookup queue: 4 pending (Chips 3 ·
  New aisle 1)`). Retries up to 3 attempts when `had_error` and still not
  found (sleeps `0.8*attempts` s); clean not-found stays unknown with qty;
  repeat scan increments qty immediately but dedupes the queued job.
  `_queue_refresh()` handles Re-lookup (delta 0, quantity unchanged).
  Verified headlessly via `test_queue_per_db_gui.py` (switch/new DB, restart
  resume, rename/delete while pending) + `TestPendingLookupQueue` in
  `test_inventory.py`. Web parity: `spoilage-tracker/web/src/inventory_products.js`
  uses the matching D1 queue table `inventory_lookup_queue` and UI poller.
- **Editable product details** (2026-12-15) — double-clicking a row opens
  `DetailPopover` as an editable form: every editable column of the products
  table (`inventory_db.EDITABLE_FIELDS` — title, brand, vendor, description,
  category, gpc_category, size, image_url, srp, cost, shelf_stock, back_stock,
  discontinued, allergens, ingredients, nutriments, quantity_on_hand) is a
  prefilled text entry / text area (the discontinued flag is a checkbox). **Save changes** validates (SRP/Cost numeric-or-blank,
  shelf/back/quantity whole >= 0, nutriments valid JSON or blank) and calls
  `InventoryDB.update_fields(upc, fields)` via the
  app's `_save_product`, which logs the changed fields and refreshes the
  list. Read-only columns (upc, lookup_status, lookup_sources, timestamps)
  are never changed by edits. Explicit blanks clear a field (unlike the
  lookup merge, which never overwrites with empty values).
- **Edit databases popup** (2026-12-15) — `EditDatabasesDialog` opened from the
  toolbar "Edit databases…" button: reorder labels with up/down (persisted
  to `databases/order.json` via `DatabaseRegistry.set_order()`, honoured by
  `list_labels()`/dropdown/CLI); **Copy database** (`DatabaseRegistry.copy()`:
  SQLite backup-API clone to the next free `<label> <n>` name via
  `copy_target()`, placed after the source in the saved order, works while
  the source is open in the GUI); rename a label (`DatabaseRegistry.rename()`
  renames `<slug>.db` + sidecars and keeps its position; the open DB is
  closed and reopened under the new name); **Clear entries**
  (`InventoryDB.clear_all()` + confirmation dialog; all product rows removed,
  the database and its label are kept; the open DB refreshes table/stats);
  delete a label (confirmation dialog shows product/unit counts and file
  path; open DB switches to Default first). `Default` can be reordered,
  copied and cleared but not renamed or deleted. "+ New database" stays on
  the main toolbar.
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
| `inventory_db.py` | Core layer: `InventoryDB` (SQLite CRUD, scan recording, stats, `import_product`, `replace_products`, `update_cloud_meta`), `DatabaseRegistry` (labeled databases), `CategoryRegistry`, `lookup_chain` (7 providers), `infer_category`, `normalize_brand`, `to_english_measures`, GTIN validation (`is_valid_gtin`), `slugify`/`display_label` |
| `scanner_app.py` | Desktop GUI launcher: PySide6 (Qt 6) UI with modern-minimal Graphite + Teal theme; legacy Tk `DetailPopover` escape hatch shares the light palette; scanner-burst detection, product table, database switching, Audit modes, Sync Data dialog, Live Mode, background cloud-sync status, export |
| `cloud_sync.py` | Desktop ↔ shared D1 catalog sync: additive push/pull/merge, backed-up wipe refresh, sync state + outbox persistence helpers (`reset_sync_state_after_wipe`) |
| `cloud_agent.py` | Background local-mode auto-pull + outbox adapter (`CloudAgent`, `SyncedInventoryDB`) |
| `barcode_scanner.py` | CLI: interactive prompt, one-shot/batch codes, `--stats`, `--search`, `--export`, `--databases`, `--label`, `--db` |
| `test_inventory.py` | Offline unit tests: GTIN validation, burst detection, DB behaviour, labeled databases, cloud import/config, background sync adapter (`FakeCloud`) |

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
- Deleting a labeled database: Default is protected; deletion always goes
  through `DatabaseRegistry.delete()` (closes the connection first for the
  open DB, removes the `.db` and its `-wal`/`-shm` sidecars, prunes the
  saved order).
- Renaming a labeled database: `DatabaseRegistry.rename()` refuses Default,
  empty labels, collisions and no-op renames; moves `.db` + sidecars; keeps
  the position in the saved order. The GUI closes the connection first when
  renaming the open database and reopens it under the new label.
- Order: `DatabaseRegistry.set_order()` writes `databases/order.json`;
  `list_labels()` returns saved-order labels first, then the rest
  alphabetically. `_refresh_db_choices()` must NOT re-sort, or reordering in
  the Edit databases popup won't show in the dropdown.
- Copying a database: `DatabaseRegistry.copy()` uses SQLite's backup API
  (safe while the source is open), targets the next free `<label> <n>`
  (`copy_target()` continues numbering when copying e.g. `Chips 2` →
  `Chips 3`), and is placed right after the source in the saved order.
- Clearing entries: `InventoryDB.clear_all()` removes all product rows only —
  the database file and label stay. The GUI confirms first (showing counts)
  and refreshes the table/stats when the cleared database is the open one.
- Manual edits: `InventoryDB.update_fields(upc, fields)` accepts only
  `EDITABLE_FIELDS`, coerces prices (`None` for blank) and quantity (int,
  clamps at 0), and clears text fields explicitly set to `""`. It never
  touches `upc`, `lookup_status`, `lookup_sources` or timestamps other than
  `updated_at`. The details dialog (`DetailPopover`) collects values from
  its entries/text areas (`vars` / `text_widgets`), validates, and calls
  `on_save(upc, fields) -> (ok, row_or_error)`.
- Categories: `DEFAULT_CATEGORIES` (60) + `CategoryRegistry` store user
  additions in `<databases>/categories.json`; `list_categories()` always
  merges defaults and returns alphabetical; `add()` normalizes with
  `normalize_category_label` and refuses case-insensitive duplicates.
  `infer_category()` assigns/conforms categories on lookup import: exact
  raw preset (incl. ">" segments), then keyword rulebook scored over
  title/raw category/brand by rule index (title > raw > brand tie-break),
  then description, else "". Rulebook pitfalls: OFF breadcrumbs start with
  "Food, Beverages & Tobacco" (never match bare "beverages"); OFF paths say
  "Fresh & Frozen Vegetables" (guard frozen rules with `(?<!fresh & )`);
  "Pretzel Crisps" is a pretzel not chips (`(?<!pretzel )` before crisps);
  "Dr Pepper" is not pepper; order product nouns before flavor words
  (chips before salt/olive oil; cheese puffs before cheese; bakery before
  produce; proteins before jams for "honey ham"). Back-test rule changes
  against the pre-remap Chips backup categories. GUI: details `category`
  is a readonly ttk.Combobox; test it with
  `"readonly" in str(combobox.cget("state"))` (cget returns a Tcl index
  object, not the string). Main-screen "＋ Add category" opens a
  `wait_window` dialog — drive it with `root.after` polling for the
  Toplevel by title. `_save_product` refuses categories not in the
  registry list. For main-table curation there are two paths sharing
  `_set_category_for_code()` (now delegating to `_set_category_for_codes()` so
  all selected rows get the category): the `Category for selected product`
  Combobox (`table_cat_combo`, kept in sync by `_on_tree_selection()` on
  `<<TreeviewSelect>>` / `refresh_list()`) and clicking a Category cell
  (`#4` from `identify_column`) to overlay an inline Combobox via
  `_open_inline_category_editor()` using `tree.bbox(row, "category")`;
  double-click in that column is intercepted so it does not open
  `DetailPopover`. Keep `table_cat_combo` in the `_on_global_key()` skip
  list, call `_close_inline_category_editor()` at the start of
  `refresh_list()`, and refresh picker values after `_add_category_ui`.
  Test headlessly under Xvfb with a temp `DatabaseRegistry(base_dir=...)`.
- Brand normalization: `normalize_brand()` applies to imported `brand` in
  `lookup_chain()` only (manual edits stay verbatim, like unit conversion).
  Do NOT blindly `.title()`: preserve short acronyms (USA, SA/NV, P&G,
  consonant-only ≤4), deliberate mixed-case (LesserEvil, PopCorners,
  McDonald's), lowercase connectors except first word; handle curly
  apostrophes, stray " s" → "'s", and caps-typo tokens (QUESt → Quest).
  Migrate existing rows through `InventoryDB.update_fields(upc, {"brand": ...})`
  after a backup; verify no other columns changed and no double/edge spaces
  remain. Wording variants (Kettle vs Kettle Brand, Mi Nina vs Mi Niña) are
  content decisions — list them for the user instead of guessing merges.
- GS1 Verified assist: `gs1_verified_url(code)` (zero-pads to GTIN-14) is
  for manual browser lookup only — gs1.org results are behind a Terms cookie
  + Google reCAPTCHA (sitekey in the form, ~30 queries/24 h) and the
  official Registry Platform/GTIN Check APIs need GS1 member credentials.
  `gtin14()` normalizes any scanned code for the URL. The `gpc_category`
  column holds the GS1 Global Product Category for cross-referencing (add
  new columns via `_migrate_columns()` ALTER TABLE so old DBs upgrade on
  open, and extend TEXT_FIELDS + ALL_FIELDS + EDITABLE_FIELDS together).
- Unit conversion (import): `to_english_measures(text, bare_grams=False)`
  in inventory_db.py is called by `lookup_chain()` for an imported `size`
  (`bare_grams=True`); the old `serving_size` field was removed in the 2026-12-19
  product-field change. Never convert manual edits
  (`update_fields`) or `nutriments` JSON. The conversion is idempotent, so
  re-running it on stored English data is a no-op. Add volume handling via
  `_METRIC_UNITS`/`ml_to_floz`; remember `_METRIC_MEASURE` needs a
  capturing unit group (group 2) — a non-capturing group breaks
  `_metric_to_imperial(float(m.group(1)), m.group(2))`.
- Lookup robustness: `lookup_chain()` is the linear fallback (first hit
  wins; providers return `("found"|"not_found", fields)` or raise; 2 errors
  in a row ⇒ assume offline and stop; `had_error` tells the queue worker to
  retry). `REQUEST_TIMEOUT = 10` per request. OpenGtinDB's demo `queryid`
  (`400000000`) is often rate-limited (`error=5`) — treated as not_found.
  The GUI queue is a single worker; never spawn a thread per scan again or
  rapid scanning will overlap/rate-limit lookups. `_poll_results` reads
  results `(code, info, hits, note, generation)` and applies the pending
  `_inflight` delta as the quantity increment.
- Sorting: `ScannerApp._sort_by(col)` is wired to every `tree.heading(...,
  command=...)`. `_sort_col` / `_sort_desc` live on the app; `refresh_list()`
  passes the fetched rows through `sort_rows(rows, col, desc)` before
  inserting them, and `_update_heading_indicators()` appends `▲`/`▼` to the
  active heading. Keep the sort applied in `refresh_list` or the list will
  reset to scan order whenever a scan/edit refreshes it.
- Switching databases in the GUI while a lookup is in flight must drop the
  result rather than write it into the wrong DB.
- Background cloud sync (`cloud_agent.py`): the GUI's current local DB must be
  opened through `ScannerApp._open_label_db()` so it gets the
  `SyncedInventoryDB` wrapper (only then do scans/edits/qty/deletes queue
  outbox ops); local mutations and outbox appends happen under `agent.lock`
  together so pull snapshots stay consistent. Keep additive semantics: cloud
  push uses `INSERT OR IGNORE`/additive add only and never overwrites cloud
  rows; pending scan deltas are subtracted from the pushed snapshot quantity
  so queued scans apply exactly once; pull refreshes only cloud-tracked rows
  (`rev` > 0) and never overwrites divergent local-owned rows; tombstones
  delete only cloud-tracked rows; under no pending local op should a pull
  clobber the row. `SyncedInventoryDB.clear_all()` stays local (database
  management is not queued). Default `databases/` registry only (`--db` and
  temp registries stay offline unless `sync_background=True`). Runtime files
  `databases/cloud-sync-state.json` + `databases/cloud-outbox.json` are
  git-ignored with `databases/`; `wipe_local_refresh` resets both. The agent
  is paused for manual Sync Data / Live Mode and stopped before exit merge.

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
8. **Tk font tuples accept only ONE family**: passing the multi-family
   `MAC["mono"] + (13,)` tuple raises `TclError: expected integer but got
   "Menlo"` (and aborts the dialog build). Use `font_family("mono")` (or
   `font_family("font")`) from `scanner_app.py`, which resolves the first
   installed family once. All long-text areas in `DetailPopover` use it.
9. **Background sync gotchas**: never call Tk from the agent thread — it
   emits events into `queue.Queue` polled by `_poll_cloud_events`. Tests must
   not touch the real cloud: pass `sync_background=True` + a temp
   `cloud-sync.json` (`BARCODE_SYNC_CONFIG`) or inject a fake request callable
   into `CloudAgent`; the committed tests use an in-memory `FakeCloud` with
   no sockets. `cloud-sync.json` holds the production token — never print or
   commit it; `cloud-sync-state.json`/`cloud-outbox.json` live under the
   git-ignored `databases/` dir. `cloud-sync.json` may also carry `"operator"`
   (employee/operator label, sent as `X-Actor`) and `"device"` (machine label,
   sent as `X-Device`; env `BARCODE_SYNC_DEVICE`; defaults to hostname) for
   the activity log. A 401 means check the token in Sync Data
   (ops stay queued); a 404 scan warning means the cloud database was
   deleted/missing — do not auto-revive deleted cloud databases.

## Next steps / ideas

- Multi-user follow-ups: done 2026-12-18 (per-field conflict/version notices,
  base_fields baselines, conflict Keep/Force defaults for web/Live/background
  outbox, employee `X-Actor` + device `X-Device` labels in `activity_log`).
  Later candidates: per-field recent-editor UI hints, structured per-device
  changelog, optional phone camera fallback, PWA manifest/icons.
- Background adapter notes: auto-pull refreshes cloud-tracked rows only;
  divergent local-owned rows (`rev` == 0) are preserved (Sync Data wipe or
  manual edit can reconcile); database management (rename/copy/clear/delete)
  stays local and is not queued to cloud; first background tick on a fresh
  install uploads local-only databases/categories/products additively.
- Wait for the owner's planned additions; likely candidates:
  - richer lookup fallbacks / offline cache,
  - sync or import/export with the Android scanner,
  - price history or reorder thresholds,
  - better nutrition display.
- Lookup HTTP mapping is now covered by mocked-HTTP tests
  (`TestLookupHttpMocked`); JS parity is covered by `web/tests` in the
  spoilage-tracker repo (`cd web && npm test`). Keep both suites green when
  changing providers or rules.

## Environment notes

- Dev machine: Linux (Ubuntu-based), user `zoat`, Python 3.14.
- The sandbox root `/home/zoat/Public/sandbox` has an `AGENTS.md` with
  workspace rules (Venice watcher) — respect it.
