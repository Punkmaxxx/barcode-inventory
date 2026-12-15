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
REQUEST_TIMEOUT = 10  # seconds per provider request

UPCITEMDB_URL = "https://api.upcitemdb.com/prod/trial/lookup?upc={code}"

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
# Unit conversion: metric -> English/US customary units for imported sizes
# --------------------------------------------------------------------------

OZ_GRAMS = 28.349523125      # 1 oz in grams
LB_GRAMS = 453.59237         # 1 lb in grams
FLOZ_ML = 29.5735295625      # 1 US fl oz in millilitres

_METRIC_UNITS = r'(?:mg|kg|grams?|ml|cl|dl|liters?|litres?|g|l)'
_ENGLISH_MEASURE = re.compile(
    r'(?<![\w.])(\d+(?:\.\d+)?)\s*(fl\.?\s*oz|ounces?|oz|lbs?|pounds?)\b\.?',
    re.I)
_METRIC_MEASURE = re.compile(
    r'(?<![\w.])(\d+(?:\.\d+)?)\s*((?:mg|kg|grams?|ml|cl|dl|liters?|litres?|g|l))\b',
    re.I)
_PAREN_METRIC = re.compile(
    r'\s*\(\s*\d+(?:\.\d+)?\s*' + _METRIC_UNITS + r'\s*\)', re.I)
_SLASH_METRIC_AFTER = re.compile(
    r'\s*/\s*\d+(?:\.\d+)?\s*' + _METRIC_UNITS + r'\b', re.I)
_SLASH_METRIC_BEFORE = re.compile(
    r'(?<![\w.])\d+(?:\.\d+)?\s*' + _METRIC_UNITS + r'\b\s*/\s*', re.I)
_BARE_NUMBER = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*$')


def _fmt_number(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def grams_to_imperial(grams: float) -> str:
    """Format a gram weight in US/English units ('1 oz', '7.2 oz', '1.1 lb').

    Rounds to the nearest 0.5 oz when within 1.5% (so 28 g -> 1 oz,
    170 g -> 6 oz, 226.8 g -> 8 oz), otherwise to one decimal; 16 oz or more
    becomes pounds.
    """
    oz = grams / OZ_GRAMS
    snapped = round(oz * 2) / 2
    if snapped > 0 and abs(oz - snapped) <= 0.015 * snapped:
        oz = snapped
    else:
        oz = round(oz, 1)
    if oz >= 16:
        lb = grams / LB_GRAMS
        snapped_lb = round(lb * 4) / 4
        if snapped_lb > 0 and abs(lb - snapped_lb) <= 0.015 * snapped_lb:
            lb = snapped_lb
        else:
            lb = round(lb, 1)
        return f"{_fmt_number(lb)} lb"
    return f"{_fmt_number(oz)} oz"


def ml_to_floz(ml: float) -> str:
    """Format a millilitre volume in US/English units ('11.2 fl oz')."""
    floz = ml / FLOZ_ML
    if floz >= 128:  # 1 US gallon
        gal = ml / (FLOZ_ML * 128)
        snapped = round(gal * 4) / 4
        if snapped > 0 and abs(gal - snapped) <= 0.015 * snapped:
            gal = snapped
        else:
            gal = round(gal, 2)
        return f"{_fmt_number(gal)} gal"
    return f"{_fmt_number(round(floz, 1))} fl oz"


def _metric_to_imperial(value: float, unit: str) -> str:
    unit = unit.lower()
    if unit in ("mg", "g", "gram", "grams", "kg"):
        grams = {"mg": value / 1000, "g": value, "gram": value,
                 "grams": value, "kg": value * 1000}[unit]
        return grams_to_imperial(grams)
    ml = {"ml": value, "cl": value * 10, "dl": value * 100,
          "l": value * 1000, "liter": value * 1000, "liters": value * 1000,
          "litre": value * 1000, "litres": value * 1000}[unit]
    return ml_to_floz(ml)


def _canonical_english(m: re.Match) -> str:
    num = _fmt_number(float(m.group(1)))
    unit = m.group(2).lower().replace(".", "").replace(" ", "")
    if unit == "floz":
        return f"{num} fl oz"
    if unit in ("oz", "ounce", "ounces"):
        return f"{num} oz"
    return f"{num} lb"


def to_english_measures(text: str, bare_grams: bool = False) -> str:
    """Convert metric weights/volumes in a size or serving string to US units.

    Examples: "500 g" -> "17.5 oz", "330 ml" -> "11.2 fl oz",
    "170 g / 6 Oz" -> "6 oz", "5 oz (142 g)" -> "5 oz",
    "1 portion (30 g)" -> "1 portion (1.1 oz)", "2 L" -> "67.6 fl oz".
    Strings that already carry an English measure are normalised and lose
    their redundant metric part; already-English strings are idempotent.
    With bare_grams=True a plain number (e.g. "28" from OFF
    serving_quantity) is treated as grams.
    """
    s = (text or "").strip()
    if not s:
        return s
    s = re.sub(r'\bONZ\b', 'oz', s, flags=re.I)
    if _ENGLISH_MEASURE.search(s):
        s = re.sub(r'\s*\(\s*\d+(?:\.\d+)?\s*' + _METRIC_UNITS + r'\s*/\s*',
                   ' (', s, flags=re.I)
        s = _PAREN_METRIC.sub("", s)
        s = _SLASH_METRIC_AFTER.sub("", s)
        s = _SLASH_METRIC_BEFORE.sub("", s)
        s = _METRIC_MEASURE.sub("", s)      # any leftover standalone metric
        s = re.sub(r'\(\s*\)', '', s)
        s = re.sub(r'[ \t]+', ' ', s).strip()
        if (s.startswith("(") and s.endswith(")")
                and s.count("(") == 1 and s.count(")") == 1):
            s = s[1:-1].strip()
        s = re.sub(r'^\s*[/|·]\s*', '', s)
        s = re.sub(r'\s*[/|·]\s*$', '', s)
        s = _ENGLISH_MEASURE.sub(_canonical_english, s)
        s = re.sub(r'\s+about\s*$', '', s, flags=re.I)
        s = re.sub(r'[ \t]+', ' ', s).strip()
    s = _METRIC_MEASURE.sub(
        lambda m: _metric_to_imperial(float(m.group(1)), m.group(2)), s)
    s = re.sub(r'[ \t]+', ' ', s).strip()
    m = re.fullmatch(r'(.+?)\s*\(\s*(.+?)\s*\)', s)
    if m and m.group(1) == m.group(2):
        s = m.group(1)
    if bare_grams:
        bm = _BARE_NUMBER.fullmatch(s)
        if bm:
            v = float(bm.group(1))
            if 5 <= v <= 5000:
                s = grams_to_imperial(v)
    return s


# --------------------------------------------------------------------------
# Brand normalization (consistent spacing + capitalization on import)
# --------------------------------------------------------------------------

_BRAND_CONNECTORS = {"of", "and", "the", "for", "with", "in", "on", "at",
                     "to", "a", "an", "by", "from"}
_BRAND_ACRONYMS = {"usa", "uk", "eu", "us", "uae", "nyc", "bbq", "llc", "ltd",
                   "inc", "plc", "gmbh", "sa", "nv", "ag", "bv", "ab", "oy",
                   "co", "cpg", "tv"}


def _cap_brand_letters(core: str) -> str:
    """Title-case one alphabetic chunk, respecting acronyms/mixed-case names."""
    letters = core.replace("'", "")
    if not letters.isalpha():
        return core
    low = letters.lower()
    if letters.isupper():
        if low in _BRAND_ACRONYMS:
            return core                      # USA, SA/NV, P&G ...
        if 2 <= len(letters) <= 4 and not any(ch in low for ch in "aeiou"):
            return core                      # consonant-only acronyms (NV, BBQ)
    if not (letters.isupper() or letters.islower()
            or re.fullmatch(r"[A-Z]{2,}[a-z]{1,2}", letters)):
        return core                          # intentional camel case: LesserEvil
    out, first = [], True
    for ch in core:
        if ch.isalpha():
            out.append(ch.upper() if first else ch.lower())
            first = False
        else:
            out.append(ch)
    return "".join(out)


def _title_brand_word(word: str) -> str:
    m = re.match(r"^([^A-Za-z0-9]*)(.*?)([^A-Za-z0-9]*)$", word)
    lead, core, tail = m.group(1), m.group(2), m.group(3)
    if not core:
        return word
    bits = re.split(r"([-/])", core)
    bits = [b if b in ("-", "/") else _cap_brand_letters(b) for b in bits]
    return lead + "".join(bits) + tail


def normalize_brand(value: str) -> str:
    """Normalize brand text: tidy spacing + consistent Title Case.

    - Whitespace (incl. NBSP/tabs/newlines) collapses and is trimmed.
    - Curly apostrophes become straight ones ("Mark’s" -> "Mark's"); a stray
      single-letter "s" after a word becomes "'s" ("Barbara s" -> "Barbara's").
    - all-lower / ALL-CAPS words become Capitalized ("KETTLE BRAND" ->
      "Kettle Brand", "living intentions" -> "Living Intentions"); short
      all-caps acronyms stay upper ("SA/NV", "USA"); deliberate mixed-case
      names are kept ("LesserEvil", "PopCorners"); "QUESt" (caps + 1-2
      trailing lowercase) is treated as an ALL-CAPS typo -> "Quest".
    - Hyphen/slash compounds are titled per part ("COCA-COLA" -> "Coca-Cola").
    - Small connectors (of, and, the, for, with, ...) are lowercased except
      as the first word ("Party Of" -> "Party of", "Snyder's of Hanover").
    """
    s = (value or "").replace("\u00a0", " ")
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    s = re.sub(r"(?<=[A-Za-z0-9])\s+[sS]\b(?=\s|$|[,.\-/&])", "'s", s)
    s = re.sub(r"\s+'", "'", s)
    out = []
    for i, w in enumerate(s.split(" ")):
        if w in ("-", "/", "&", "|"):
            out.append(w)
        elif w.lower() in _BRAND_CONNECTORS and i > 0:
            out.append(w.lower())
        else:
            out.append(_title_brand_word(w))
    return " ".join(out)


# --------------------------------------------------------------------------
# Online lookup
# --------------------------------------------------------------------------


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


def _fetch_json(url: str):
    return json.loads(_fetch_text(url))


# Each provider function takes a barcode and returns (status, fields):
#   ("found", {...}) | ("not_found", {})
# Network / HTTP failures propagate as exceptions; the chain treats them as
# errors (worth retrying) and continues with the next provider.

OFF_FIELDS = ("product_name,brands,manufacturing_places,generic_name,"
              "categories,quantity,serving_quantity,image_front_url,image_url,"
              "nutriments,serving_size,allergens,ingredients_text")


def _parse_off_product(p: dict) -> dict:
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
    }


def make_off_provider(host: str):
    """Provider for one Open * Facts database host."""
    def provider(code: str) -> tuple[str, dict]:
        url = f"https://{host}/api/v2/product/{code}.json?fields={OFF_FIELDS}"
        try:
            data = _fetch_json(url)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:  # not found (or another Open * Facts type)
                return "not_found", {}
            raise
        if data.get("status") != 1:
            return "not_found", {}
        return "found", _parse_off_product(data.get("product") or {})
    return provider


def provider_upcitemdb(code: str) -> tuple[str, dict]:
    """UPCitemdb trial lookup (free, no key; ~100 requests/day)."""
    try:
        data = _fetch_json(UPCITEMDB_URL.format(code=code))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "not_found", {}
        raise
    items = data.get("items") or []
    if not items:
        return "not_found", {}
    it = items[0]
    images = it.get("images") or []
    offers = it.get("offers") or []
    prices = [o.get("price") for o in offers
              if isinstance(o, dict) and o.get("price") is not None]
    currency = ""
    if offers and isinstance(offers[0], dict):
        currency = offers[0].get("currency") or ""
    return "found", {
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
        "currency": currency,
    }


OPENGTINDB_URL = ("https://opengtindb.org/?ean={code}&cmd=query"
                  "&queryid=400000000")


def parse_opengtindb(text: str) -> dict | None:
    """Parse an opengtindb.org text response; None when it has no product."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line == "---" or "=" not in line:
            continue
        key, _, value = line.partition("=")
        fields[key.strip()] = value.strip()
    if fields.get("error") != "0":
        return None
    title = fields.get("detailname") or fields.get("name") or ""
    if not title:
        return None
    cats = [c for c in (fields.get("maincat"), fields.get("subcat")) if c]
    return {
        "title": title,
        "brand": fields.get("vendor") or "",
        "description": fields.get("descr") or "",
        "category": " > ".join(cats),
        "size": "",
        "image_url": "",
    }


def provider_opengtindb(code: str) -> tuple[str, dict]:
    """Open EAN / GTIN database (free demo queryid; may be rate-limited)."""
    parsed = parse_opengtindb(_fetch_text(OPENGTINDB_URL.format(code=code)))
    if not parsed:
        return "not_found", {}
    return "found", parsed


def provider_openlibrary(code: str) -> tuple[str, dict]:
    """Open Library ISBN lookup (books only: ISBN-13 codes 978/979)."""
    if len(code) != 13 or not code.startswith(("978", "979")):
        return "not_found", {}
    url = f"https://openlibrary.org/isbn/{code}.json"
    try:
        data = _fetch_json(url)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "not_found", {}
        raise
    if not isinstance(data, dict) or data.get("error") or not data.get("title"):
        return "not_found", {}
    publishers = data.get("publishers") or []
    covers = data.get("covers") or []
    pages = data.get("number_of_pages")
    cover_id = covers[0] if covers and isinstance(covers[0], int) else 0
    return "found", {
        "title": data.get("title") or "",
        "brand": publishers[0] if publishers else "",
        "manufacturer": "",
        "description": "",
        "category": "Books",
        "size": f"{pages} pages" if pages else "",
        "model": "",
        "color": "",
        "image_url": (f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
                      if cover_id > 0 else ""),
        "nutriments": "",
        "serving_size": "",
        "allergens": "",
        "ingredients": "",
    }


# Linear fallback order: the first provider that finds the product wins.
# The Open * Facts family is unlimited and keyless, so it comes first (and
# covers most groceries); UPCitemdb (100 free lookups/day) is only asked when
# all Open * Facts databases miss; Open Library is gated to ISBN-13 codes.
PROVIDERS = [
    ("openfoodfacts", make_off_provider("world.openfoodfacts.org")),
    ("openbeautyfacts", make_off_provider("world.openbeautyfacts.org")),
    ("openpetfoodfacts", make_off_provider("world.openpetfoodfacts.org")),
    ("openproductsfacts", make_off_provider("world.openproductsfacts.org")),
    ("upcitemdb", provider_upcitemdb),
    ("opengtindb", provider_opengtindb),
    ("openlibrary", provider_openlibrary),
]


def lookup_chain(code: str) -> tuple[dict, list[str], bool]:
    """Try providers in PROVIDERS order; the first hit wins.

    "Not found" simply moves on to the next source. A provider exception
    (timeout, DNS failure, HTTP error) sets ``had_error`` and also moves on;
    after two consecutive failures with no clean answer the connection is
    assumed to be down and the chain stops early instead of waiting on every
    host. Returns (info, [hit_source], had_error).
    """
    hits: list[str] = []
    had_error = False
    error_streak = 0
    for name, provider in PROVIDERS:
        try:
            status, fields = provider(code)
        except Exception:
            had_error = True
            error_streak += 1
            if error_streak >= 2:
                break
            continue
        error_streak = 0
        if status == "found":
            info = dict(fields)
            # Imported weights/measures always land in English/US units.
            if info.get("size"):
                info["size"] = to_english_measures(str(info["size"]),
                                                   bare_grams=True)
            if info.get("serving_size"):
                info["serving_size"] = to_english_measures(
                    str(info["serving_size"]))
            # Imported brand names share one spacing/capitalization style.
            if info.get("brand"):
                info["brand"] = normalize_brand(str(info["brand"]))
            info["lookup_status"] = "found"
            return info, [name], had_error
    return {"lookup_status": "not_found"}, hits, had_error


def lookup_and_report(code: str) -> tuple[dict, list[str]]:
    """Linear lookup with fallback: returns (info, [provider_that_hit])."""
    info, hits, _had_error = lookup_chain(code)
    return info, hits


# --------------------------------------------------------------------------
# GS1 Verified lookup (manual assist + GTIN normalization)
# --------------------------------------------------------------------------

def gtin14(code: str) -> str:
    """Canonical GTIN-14 for a code: digits only, left-padded with zeros.

    This is the "leading 00" correction GS1 applies before matching a
    product: UPC-A 850077328084 becomes GTIN-14 00850077328084. Returns
    "" if the input contains no digits.
    """
    digits = re.sub(r"\D", "", code or "")
    return digits[-14:].zfill(14) if digits else ""


def gs1_verified_url(code: str) -> str:
    """Public GS1 "Verified by GS1" results page URL for a code.

    The page is interactive (Terms of Use + Google reCAPTCHA, 30 free
    queries per 24 h), so it is a manual browser lookup rather than an
    automated provider. The GTIN is zero-padded to GTIN-14 for the query.
    """
    return ("https://www.gs1.org/services/verified-by-gs1/results"
            f"?gtin={gtin14(code)}")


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
    gpc_category     TEXT DEFAULT '',            -- GS1 Global Product Category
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
               "gpc_category", "size", "model", "color", "image_url",
               "currency", "serving_size", "allergens", "ingredients",
               "nutriments")

ALL_FIELDS = ("upc", "title", "brand", "manufacturer", "description",
              "category", "gpc_category", "size", "model", "color",
              "image_url", "lowest_price", "highest_price", "currency",
              "serving_size", "allergens", "ingredients", "nutriments",
              "lookup_status", "lookup_sources", "quantity_on_hand",
              "last_scanned_at", "created_at", "updated_at")

# Columns a user may edit by hand from the product-details dialog.
EDITABLE_FIELDS = ("title", "brand", "manufacturer", "description",
                   "category", "gpc_category", "size", "model", "color",
                   "image_url", "lowest_price", "highest_price", "currency",
                   "serving_size", "allergens", "ingredients",
                   "nutriments", "quantity_on_hand")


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
        """Display labels of existing database files, in saved order.

        Labels saved via set_order() come first, in that order; any other
        existing labels follow alphabetically (so a fresh install is sorted).
        """
        labels: list[str] = []
        if self.base_dir.is_dir():
            labels = [self.label_for_path(p)
                      for p in sorted(self.base_dir.glob("*.db"))]
        default_label = display_label(DEFAULT_DATABASE_LABEL)
        if self.legacy_path.is_file() and default_label not in labels:
            labels.append(default_label)
        existing = sorted(set(labels))
        by_slug = {slugify(lbl): lbl for lbl in existing}
        ordered: list[str] = []
        for saved in self._load_order():
            label = by_slug.get(slugify(saved))
            if label and label not in ordered:
                ordered.append(label)
        for label in existing:
            if label not in ordered:
                ordered.append(label)
        return ordered

    # -- ordering ---------------------------------------------------------
    @property
    def order_path(self) -> Path:
        return self.base_dir / "order.json"

    def _load_order(self) -> list[str]:
        try:
            data = json.loads(self.order_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, str)]

    def _save_order(self, labels: list[str]) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.order_path.write_text(json.dumps(labels, indent=2),
                                   encoding="utf-8")

    def set_order(self, labels: list[str]) -> None:
        """Persist the display order for the labeled databases."""
        seen: set[str] = set()
        normalized: list[str] = []
        for label in labels:
            slug = slugify(label)
            if slug in seen:
                continue
            seen.add(slug)
            normalized.append(display_label(slug))
        self._save_order(normalized)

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

    # -- deleting ---------------------------------------------------------
    def delete(self, label: str) -> tuple[bool, str]:
        """Delete a labeled database file (plus its SQLite -wal/-shm sidecars).

        The 'default' database is protected -- it is the catch-all / legacy
        location that holds the owner's main inventory. Deleting a label that
        does not exist is refused. Returns (success, human-readable message).
        Callers must close any open connection to the database first.
        """
        slug = slugify(label)
        shown = display_label(slug)
        if slug == DEFAULT_DATABASE_LABEL:
            return False, "The Default database is protected and cannot be deleted."
        path = self.path_for(label)
        if not path.is_file():
            return False, f"No database labeled '{shown}' exists."
        for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        order = self._load_order()
        if order:
            kept = [lbl for lbl in order if slugify(lbl) != slug]
            if kept != order:
                self._save_order(kept)
        return True, f"Deleted database '{shown}' ({path.name})."

    def rename(self, old_label: str, new_label: str) -> tuple[bool, str]:
        """Rename a labeled database file (moving -wal/-shm sidecars too).

        The 'default' database is protected, as are collisions with an
        existing label. Returns (success, human-readable message).
        Callers must close any open connection to the database first.
        """
        if not (new_label or "").strip():
            return False, "Enter a new label first."
        old_slug = slugify(old_label)
        new_slug = slugify(new_label)
        old_shown = display_label(old_slug)
        new_shown = display_label(new_slug)
        if old_slug == DEFAULT_DATABASE_LABEL:
            return False, "The Default database is protected and cannot be renamed."
        src = self.path_for(old_label)
        if not src.is_file():
            return False, f"No database labeled '{old_shown}' exists."
        if new_slug == old_slug:
            return False, f"The database is already labeled '{old_shown}'."
        dst = self.path_for(new_label)
        if dst.exists():
            return False, f"A database labeled '{new_shown}' already exists."
        for suffix in ("", "-wal", "-shm"):
            s = Path(str(src) + suffix)
            if s.exists():
                s.rename(Path(str(dst) + suffix))
        order = self._load_order()
        if order:
            updated = [new_shown if slugify(lbl) == old_slug else lbl
                       for lbl in order]
            if updated != order:
                self._save_order(updated)
        return True, f"Renamed '{old_shown}' to '{new_shown}' ({dst.name})."

    # -- copying ----------------------------------------------------------
    def copy_target(self, label: str) -> str:
        """Next free label for a copy: '<label> 2', '<label> 3', ...

        If the selected label is itself a numbered copy (e.g. 'Chips 2') and
        its base ('Chips') exists, numbering continues from the base, so
        copying 'Chips 2' gives 'Chips 3' rather than 'Chips 2 2'.
        """
        base = display_label(slugify(label))
        m = re.match(r"^(.*?)\s+\d+$", base)
        if m and m.group(1).strip() and self.exists(m.group(1).strip()):
            base = m.group(1).strip()
        n = 2
        while self.exists(f"{base} {n}"):
            n += 1
        return f"{base} {n}"

    def copy(self, label: str) -> tuple[bool, str]:
        """Clone a labeled database to the next free '<label> <n>' name.

        Uses SQLite's backup API so the copy is complete and consistent even
        if the source database is open in the GUI. The copy is placed right
        after the source in the saved order, when an order exists.
        Returns (success, human-readable message).
        """
        src_shown = display_label(slugify(label))
        if not self.exists(label):
            return False, f"No database labeled '{src_shown}' exists."
        src_path = (self.legacy_path
                    if slugify(label) == DEFAULT_DATABASE_LABEL
                    and self.legacy_path.is_file()
                    else self.path_for(label))
        target = self.copy_target(label)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        dst_path = self.path_for(target)
        src = sqlite3.connect(str(src_path))
        try:
            dst = sqlite3.connect(str(dst_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        order = self._load_order()
        if order:
            idx = next((i for i, lbl in enumerate(order)
                        if slugify(lbl) == slugify(label)), None)
            if idx is not None and slugify(target) not in {
                    slugify(x) for x in order}:
                order.insert(idx + 1, target)
                self._save_order(order)
        return True, (f"Copied '{src_shown}' to '{target}' "
                      f"({dst_path.name}).")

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
            self._migrate_columns()
            self.conn.commit()

    # -- internal helpers -------------------------------------------------
    def _migrate_columns(self) -> None:
        """Add columns introduced after an older database was created."""
        cols = {row["name"] for row in
                self.conn.execute("PRAGMA table_info(products)")}
        if "gpc_category" not in cols:
            self.conn.execute(
                "ALTER TABLE products ADD COLUMN gpc_category TEXT DEFAULT ''")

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
                        gpc_category, size, model, color, image_url,
                        lowest_price, highest_price, currency, serving_size,
                        allergens, ingredients, nutriments, lookup_status,
                        lookup_sources, quantity_on_hand, last_scanned_at,
                        created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (code,
                     values["title"], values["brand"], values["manufacturer"],
                     values["description"], values["category"],
                     values["gpc_category"], values["size"], values["model"],
                     values["color"], values["image_url"], lowest, highest,
                     values["currency"], values["serving_size"],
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

    def clear_all(self) -> int:
        """Delete every product row (the database itself is kept).

        Returns the number of entries removed.
        """
        with self._lock:
            cur = self.conn.execute("DELETE FROM products")
            self.conn.commit()
            return max(0, cur.rowcount)

    def update_fields(self, code: str, fields: dict) -> dict | None:
        """Update manually edited fields for one product row.

        Unlike record_scan(), an explicit empty text value clears the field
        (the user meant it). Price fields accept None/blank for 'unset';
        quantity_on_hand must be an integer (negatives clamp to 0). Unknown
        or read-only keys are ignored. Returns the updated row, or None if
        the UPC is not in the database. Raises ValueError for bad numbers.
        """
        updates: dict = {}
        for key, value in fields.items():
            if key not in EDITABLE_FIELDS:
                continue
            if key in ("lowest_price", "highest_price"):
                if value is None or str(value).strip() == "":
                    updates[key] = None
                else:
                    try:
                        updates[key] = float(value)
                    except (TypeError, ValueError):
                        raise ValueError(
                            f"{key.replace('_', ' ')} must be a number")
            elif key == "quantity_on_hand":
                try:
                    updates[key] = max(0, int(value))
                except (TypeError, ValueError):
                    raise ValueError(
                        "quantity on hand must be a whole number")
            else:
                updates[key] = "" if value is None else str(value)
        with self._lock:
            if self.get(code) is None:
                return None
            if updates:
                updates["updated_at"] = self._now()
                sets = ", ".join(f"{col} = ?" for col in updates)
                self.conn.execute(
                    f"UPDATE products SET {sets} WHERE upc = ?",
                    [*updates.values(), code])
                self.conn.commit()
            return self.get(code)

    # -- reads ------------------------------------------------------------
    def get(self, code: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM products WHERE upc = ?", (code,)).fetchone()
        return dict(row) if row else None

    def search(self, query: str = "", limit: int = 500) -> list[dict]:
        """Substring search across upc/title/brand/category/GS1 category.
        Empty query returns the most recently scanned products first."""
        like = f"%{query.strip()}%"
        with self._lock:
            if query.strip():
                rows = self.conn.execute(
                    """SELECT * FROM products
                       WHERE upc LIKE ? OR title LIKE ? OR brand LIKE ?
                          OR category LIKE ? OR gpc_category LIKE ?
                       ORDER BY last_scanned_at DESC LIMIT ?""",
                    (like, like, like, like, like, limit)).fetchall()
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
