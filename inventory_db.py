"""Inventory database + online product lookup for UPC/EAN barcodes.

The lookup merges two free, no-key APIs:
  * UPCitemdb trial endpoint  - retail-oriented (title, brand, size, images, prices)
  * Open Food Facts           - food-oriented (brands, categories, quantity, image, nutrition)

Any network failure just produces a "not_found" record (stored with
lookup_status='not_found') so a scan is never lost because the network is down;
re-run the lookup later to fill the details in.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

USER_AGENT = "BarcodeInventoryApp/1.0 (personal inventory; python-urllib)"
REQUEST_TIMEOUT = 15  # seconds

UPCITEMDB_URL = "https://api.upcitemdb.com/prod/trial/lookup?upc={code}"
OPENFOODFACTS_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"

# --------------------------------------------------------------------------
# GTIN validation (UPC-A, EAN-13, EAN-8, GTIN-14, in-store codes...)
# --------------------------------------------------------------------------

def is_valid_gtin(code: str) -> bool:
    """Check digit validation for any GTIN: positions from the right are
    multiplied by 3,1,3,1... and the check digit must complete the sum
    to a multiple of 10."""
    if not code or not code.isdigit():
        return False
    if not (8 <= len(code) <= 14):
        return False
    total = sum(int(ch) * (3 if i % 2 == 0 else 1)
                for i, ch in enumerate(reversed(code[:-1])))
    return (10 - total % 10) % 10 == int(code[-1])


def normalize_code(raw: str) -> str:
    """Strip surrounding whitespace/newlines the scanner may append.

    The code is otherwise kept exactly as scanned: do not strip a leading
    zero. A 13-digit code with a leading zero is a valid EAN-13, and
    zero-stripping would corrupt GTIN-14 / UPC-A padding."""
    return raw.strip()


# --------------------------------------------------------------------------
# Online lookup
# --------------------------------------------------------------------------

def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def lookup_upcitemdb(code: str) -> dict:
    """Return a partial product dict from UPCitemdb, or {} if not found."""
    try:
        data = _get_json(UPCITEMDB_URL.format(code=code))
    except Exception:
        return {}
    items = data.get("items") or []
    if not items:
        return {}
    it = items[0]
    images = it.get("images") or []
    offers = it.get("offers") or []
    prices = [o.get("price") for o in offers
              if isinstance(o, dict) and o.get("price") is not None]
    return {
        "title": it.get("title") or "",
        "brand": it.get("brand") or "",
        "manufacturer": it.get("manufacturer") or "",
        "description": it.get("description") or "",
        "category": it.get("category") or "",
        "size": it.get("size") or "",
        "model": it.get("model") or "",
        "color": it.get("color") or "",
        "image_url": images[0] if images else "",
        "lowest_price": min(prices) if prices else None,
        "highest_price": max(prices) if prices else None,
        "currency": (offers[0].get("currency") if offers and isinstance(offers[0], dict) else "") or "",
        "source": "upcitemdb",
    }


def lookup_openfoodfacts(code: str) -> dict:
    """Return a partial product dict from Open Food Facts, or {} if not found."""
    try:
        data = _get_json(OPENFOODFACTS_URL.format(code=code))
    except Exception:
        return {}
    if data.get("status") != 1:
        return {}
    p = data.get("product") or {}
    # nutrient levels arrive as a dict; keep a compact JSON summary
    nutriments = p.get("nutriments")
    return {
        "title": p.get("product_name") or "",
        "brand": (p.get("brands") or "").split(",")[0].strip(),
        "manufacturer": p.get("manufacturing_places") or "",
        "description": p.get("generic_name") or "",
        "category": p.get("categories") or "",
        "size": p.get("quantity") or p.get("serving_quantity") or "",
        "model": "",
        "color": "",
        "image_url": p.get("image_front_url") or p.get("image_url") or "",
        "nutriments": json.dumps(nutriments, sort_keys=True) if nutriments else "",
        "serving_size": p.get("serving_size") or "",
        "allergens": p.get("allergens") or "",
        "ingredients": p.get("ingredients_text") or "",
        "source": "openfoodfacts",
    }


def lookup_and_report(code: str) -> tuple[dict, list[str]]:
    """Merge both providers (UPCitemdb first, Open Food Facts fills gaps)
    and return (merged_info, list_of_provider_names_that_hit)."""
    merged: dict = {}
    hits: list[str] = []
    for name, fn in (("upcitemdb", lookup_upcitemdb),
                     ("openfoodfacts", lookup_openfoodfacts)):
        part = fn(code)
        if part:
            hits.append(name)
        for key, value in part.items():
            if key == "source":
                continue
            if key not in merged or merged[key] in ("", None):
                merged[key] = value
    merged["lookup_status"] = "found" if hits else "not_found"
    return merged, hits


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    upc              TEXT PRIMARY KEY,
    title            TEXT DEFAULT '',
    brand            TEXT DEFAULT '',
    manufacturer     TEXT DEFAULT '',
    description      TEXT DEFAULT '',
    category         TEXT DEFAULT '',
    size             TEXT DEFAULT '',
    model            TEXT DEFAULT '',
    color            TEXT DEFAULT '',
    image_url        TEXT DEFAULT '',
    lowest_price     REAL,
    highest_price    REAL,
    currency         TEXT DEFAULT '',
    serving_size     TEXT DEFAULT '',
    allergens        TEXT DEFAULT '',
    ingredients      TEXT DEFAULT '',
    nutriments       TEXT DEFAULT '',
    lookup_status    TEXT DEFAULT 'not_found',   -- found | not_found
    lookup_sources   TEXT DEFAULT '',            -- csv of providers that hit
    quantity_on_hand INTEGER DEFAULT 0,
    last_scanned_at  TEXT DEFAULT '',
    created_at       TEXT DEFAULT '',
    updated_at       TEXT DEFAULT ''
);
"""

TEXT_FIELDS = ("title", "brand", "manufacturer", "description", "category",
               "size", "model", "color", "image_url", "currency",
               "serving_size", "allergens", "ingredients", "nutriments")

ALL_FIELDS = ("upc", "title", "brand", "manufacturer", "description",
              "category", "size", "model", "color", "image_url",
              "lowest_price", "highest_price", "currency", "serving_size",
              "allergens", "ingredients", "nutriments", "lookup_status",
              "lookup_sources", "quantity_on_hand", "last_scanned_at",
              "created_at", "updated_at")


# --------------------------------------------------------------------------
# Labeled databases (one SQLite file per label, e.g. one per store aisle)
# --------------------------------------------------------------------------

DATABASES_DIRNAME = "databases"
DEFAULT_DATABASE_LABEL = "default"


def slugify(label: str) -> str:
    """Turn a display label ('Canned Goods') into a filesystem-safe slug
    ('canned-goods'). Empty/garbage labels fall back to 'database'."""
    slug = re.sub(r"[^a-z0-9]+", "-", (label or "").strip().lower()).strip("-")
    return slug or "database"


def display_label(slug: str) -> str:
    """Display form of a slug: 'canned-goods' -> 'Canned Goods'."""
    words = [w for w in (slug or "").replace("-", " ").split() if w]
    if not words:
        return "Default"
    text = " ".join(words)
    return text[:1].upper() + text[1:]


class DatabaseRegistry:
    """Manages a folder of labeled inventory databases.

    Each label (e.g. a grocery-store aisle) maps to ``<slug>.db`` inside
    the folder. Opening a label that does not exist yet creates it.

    Special case: the 'default' label maps to a pre-existing legacy
    ``inventory.db`` next to the scripts when one is present, so existing
    single-database users keep their data and see it as 'Default'.
    """

    def __init__(self, base_dir=None):
        if base_dir is None:
            base_dir = Path(__file__).resolve().parent / DATABASES_DIRNAME
        self.base_dir = Path(base_dir)
        self.legacy_path = self.base_dir.parent / "inventory.db"

    # -- labels & paths ---------------------------------------------------
    @staticmethod
    def label_for_path(path) -> str:
        return display_label(Path(path).stem)

    def path_for(self, label: str) -> Path:
        return self.base_dir / f"{slugify(label)}.db"

    def exists(self, label: str) -> bool:
        if slugify(label) == DEFAULT_DATABASE_LABEL and self.legacy_path.is_file():
            return True
        return self.path_for(label).is_file()

    def list_labels(self) -> list[str]:
        """Display labels of existing database files, sorted."""
        labels: list[str] = []
        if self.base_dir.is_dir():
            labels = [self.label_for_path(p)
                      for p in sorted(self.base_dir.glob("*.db"))]
        default_label = display_label(DEFAULT_DATABASE_LABEL)
        if self.legacy_path.is_file() and default_label not in labels:
            labels.append(default_label)
        return sorted(set(labels))

    # -- opening ----------------------------------------------------------
    def open(self, label: str) -> InventoryDB:
        """Open (creating if needed) the database for a label."""
        if slugify(label) == DEFAULT_DATABASE_LABEL and self.legacy_path.is_file():
            return InventoryDB(str(self.legacy_path))
        self.base_dir.mkdir(parents=True, exist_ok=True)
        return InventoryDB(str(self.path_for(label)))

    def open_path(self, path) -> InventoryDB:
        """Open a database by explicit file path."""
        return InventoryDB(str(path))

    def default_db(self) -> InventoryDB:
        """The database to open when no label/path was requested."""
        return self.open(DEFAULT_DATABASE_LABEL)

    # -- reporting --------------------------------------------------------
    def total_stats(self) -> list[tuple[str, dict]]:
        """(label, stats) for every known database, for reporting."""
        out: list[tuple[str, dict]] = []
        for label in self.list_labels():
            db = self.open(label)
            try:
                out.append((label, db.stats()))
            finally:
                db.close()
        return out


class InventoryDB:
    """SQLite-backed inventory. Thread-safe enough for a desktop app:
    a lock serializes writes from the GUI thread and lookup workers."""

    def __init__(self, path: str = "inventory.db"):
        self.path = str(path)
        # RLock: record_scan() holds the lock while calling get().
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        with self._lock:
            self.conn.execute(SCHEMA)
            self.conn.commit()

    # -- internal helpers -------------------------------------------------
    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    # -- writes -----------------------------------------------------------
    def record_scan(self, code: str, info: dict | None = None,
                    sources: list[str] | None = None,
                    quantity_delta: int = 1) -> dict:
        """Insert or update one scanned code.

        Existing non-empty fields are never overwritten by empty lookup
        values, so re-scanning can't blank out good data. quantity_on_hand
        always moves by quantity_delta (default +1 per scan)."""
        now = self._now()
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM products WHERE upc = ?", (code,))
            row = cur.fetchone()
            if row is None:
                values = {f: "" for f in TEXT_FIELDS}
                values.update({k: v for k, v in (info or {}).items()
                               if k in TEXT_FIELDS and v})
                lowest = (info or {}).get("lowest_price")
                highest = (info or {}).get("highest_price")
                self.conn.execute(
                    """INSERT INTO products
                       (upc, title, brand, manufacturer, description, category,
                        size, model, color, image_url, lowest_price, highest_price,
                        currency, serving_size, allergens, ingredients, nutriments,
                        lookup_status, lookup_sources, quantity_on_hand,
                        last_scanned_at, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (code,
                     values["title"], values["brand"], values["manufacturer"],
                     values["description"], values["category"], values["size"],
                     values["model"], values["color"], values["image_url"],
                     lowest, highest, values["currency"], values["serving_size"],
                     values["allergens"], values["ingredients"],
                     values["nutriments"],
                     (info or {}).get("lookup_status", "not_found"),
                     ",".join(sources or []), quantity_delta,
                     now, now, now))
            else:
                sets = ["quantity_on_hand = quantity_on_hand + ?",
                        "last_scanned_at = ?", "updated_at = ?"]
                params: list = [quantity_delta, now, now]
                for field in TEXT_FIELDS:
                    val = (info or {}).get(field)
                    if val:
                        sets.append(f"{field} = ?")
                        params.append(val)
                for field in ("lowest_price", "highest_price"):
                    val = (info or {}).get(field)
                    if val is not None:
                        sets.append(f"{field} = ?")
                        params.append(val)
                status = (info or {}).get("lookup_status")
                if status:
                    sets.append("lookup_status = ?")
                    params.append(status)
                if sources:
                    sets.append("lookup_sources = ?")
                    params.append(",".join(sources))
                params.append(code)
                self.conn.execute(
                    f"UPDATE products SET {', '.join(sets)} WHERE upc = ?",
                    params)
            self.conn.commit()
            return self.get(code) or {}

    def set_quantity(self, code: str, quantity: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE products SET quantity_on_hand = ?, updated_at = ? "
                "WHERE upc = ?", (max(0, quantity), self._now(), code))
            self.conn.commit()

    def delete(self, code: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM products WHERE upc = ?", (code,))
            self.conn.commit()
            return cur.rowcount > 0

    # -- reads ------------------------------------------------------------
    def get(self, code: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM products WHERE upc = ?", (code,)).fetchone()
        return dict(row) if row else None

    def search(self, query: str = "", limit: int = 500) -> list[dict]:
        """Substring search across upc/title/brand/category. Empty query
        returns the most recently scanned products first."""
        like = f"%{query.strip()}%"
        with self._lock:
            if query.strip():
                rows = self.conn.execute(
                    """SELECT * FROM products
                       WHERE upc LIKE ? OR title LIKE ? OR brand LIKE ?
                          OR category LIKE ?
                       ORDER BY last_scanned_at DESC LIMIT ?""",
                    (like, like, like, like, limit)).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM products ORDER BY last_scanned_at DESC "
                    "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def all_products(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM products ORDER BY upc").fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        with self._lock:
            total, found, qty = self.conn.execute(
                """SELECT COUNT(*),
                          COALESCE(SUM(lookup_status='found'),0),
                          COALESCE(SUM(quantity_on_hand),0)
                   FROM products""").fetchone()
        return {"products": total, "identified": found, "units": qty}

    def close(self) -> None:
        with self._lock:
            self.conn.close()


if __name__ == "__main__":  # quick smoke test: python inventory_db.py <upc>
    import sys
    code = sys.argv[1] if len(sys.argv) > 1 else "012000161155"
    info, hits = lookup_and_report(code)
    print("valid GTIN:", is_valid_gtin(code), "| providers:", hits)
    for k in ("title", "brand", "size", "category", "image_url",
              "lowest_price", "highest_price", "currency"):
        print(f"  {k}: {info.get(k)!r}")
