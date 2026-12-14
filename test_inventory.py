"""Offline unit tests: python3 -m unittest test_inventory -v
(or plain: python3 test_inventory.py)"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from inventory_db import (DEFAULT_DATABASE_LABEL, DatabaseRegistry,
                          InventoryDB, display_label, is_valid_gtin,
                          normalize_code, slugify)
from scanner_app import is_rapid_sequence


class TestGtinValidation(unittest.TestCase):
    def test_valid_codes(self):
        for code in ("012000161155",     # UPC-A (LIFEWTR example)
                     "036000291452",     # UPC-A (example 2)
                     "5449000000996",    # EAN-13 (Coca-Cola)
                     "0012000161155",    # GTIN-14 form of the same UPC
                     "73513537"):        # EAN-8
            self.assertTrue(is_valid_gtin(code), code)

    def test_invalid_codes(self):
        for code in ("012000161156",     # check digit flipped
                     "123456789013",     # checksum fails
                     "01200016115",      # too short
                     "012000161155000",  # too long
                     "01200A161155",     # non-numeric
                     ""):
            self.assertFalse(is_valid_gtin(code), code)

    def test_normalize_strips_whitespace(self):
        self.assertEqual(normalize_code("  012000161155\r\n"), "012000161155")


class TestRapidSequence(unittest.TestCase):
    def test_scanner_burst(self):
        times = [0.0, 0.003, 0.006, 0.009, 0.012, 0.015]
        self.assertTrue(is_rapid_sequence(times))

    def test_human_typing_rejected(self):
        times = [0.0, 0.15, 0.3, 0.45, 0.6]
        self.assertFalse(is_rapid_sequence(times))

    def test_empty_and_single(self):
        self.assertFalse(is_rapid_sequence([]))
        self.assertFalse(is_rapid_sequence([1.0]))


class DbTestCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db = InventoryDB(self.path)

    def tearDown(self):
        self.db.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + suffix)
            except FileNotFoundError:
                pass


class TestInventoryDB(DbTestCase):
    SAMPLE = {
        "title": "Test Water 1L", "brand": "Acme", "manufacturer": "Acme Inc",
        "description": "Still water", "category": "Water", "size": "1 L",
        "image_url": "https://example.com/img.jpg", "lowest_price": 0.89,
        "highest_price": 1.49, "currency": "USD", "lookup_status": "found",
    }

    def test_first_scan_inserts_and_counts(self):
        rec = self.db.record_scan("012000161155", dict(self.SAMPLE),
                                  ["upcitemdb"], 1)
        self.assertEqual(rec["quantity_on_hand"], 1)
        self.assertEqual(rec["title"], "Test Water 1L")
        self.assertEqual(rec["lookup_sources"], "upcitemdb")
        self.assertEqual(rec["lowest_price"], 0.89)

    def test_rescan_only_increments_quantity(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 1)
        rec = self.db.record_scan("012000161155", None, [], 1)
        self.assertEqual(rec["quantity_on_hand"], 2)
        self.assertEqual(rec["title"], "Test Water 1L")  # data preserved

    def test_unknown_scan_stored_for_later_retry(self):
        rec = self.db.record_scan("5449000000996", {"lookup_status": "not_found"},
                                  [], 1)
        self.assertEqual(rec["lookup_status"], "not_found")
        self.assertEqual(rec["title"], "")
        self.assertEqual(rec["quantity_on_hand"], 1)

    def test_late_lookup_fills_in_without_resetting_qty(self):
        self.db.record_scan("5449000000996", {"lookup_status": "not_found"}, [], 1)
        self.db.record_scan("5449000000996", None, [], 1)
        rec = self.db.record_scan("5449000000996", dict(self.SAMPLE),
                                  ["openfoodfacts"], 1)
        self.assertEqual(rec["lookup_status"], "found")
        self.assertEqual(rec["title"], "Test Water 1L")
        self.assertEqual(rec["quantity_on_hand"], 3)

    def test_empty_lookup_values_do_not_overwrite(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 1)
        rec = self.db.record_scan("012000161155",
                                  {"title": "", "brand": "",
                                   "lookup_status": "not_found"}, [], 0)
        self.assertEqual(rec["title"], "Test Water 1L")
        self.assertEqual(rec["brand"], "Acme")

    def test_search_and_stats(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 2)
        self.db.record_scan("5449000000996",
                            {"title": "Cola 330ml", "brand": "ColaCo",
                             "lookup_status": "found"}, ["openfoodfacts"], 3)
        self.assertEqual(len(self.db.search("water")), 1)
        self.assertEqual(len(self.db.search("ColaCo")), 1)
        self.assertEqual(len(self.db.search("54490")), 1)
        self.assertEqual(len(self.db.search("")), 2)
        s = self.db.stats()
        self.assertEqual((s["products"], s["identified"], s["units"]), (2, 2, 5))

    def test_quantity_and_delete(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 1)
        self.db.set_quantity("012000161155", 7)
        self.assertEqual(self.db.get("012000161155")["quantity_on_hand"], 7)
        self.db.set_quantity("012000161155", -3)  # clamps at 0
        self.assertEqual(self.db.get("012000161155")["quantity_on_hand"], 0)
        self.assertTrue(self.db.delete("012000161155"))
        self.assertIsNone(self.db.get("012000161155"))
        self.assertFalse(self.db.delete("012000161155"))


class TestLabeledDatabases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "databases"
        self.reg = DatabaseRegistry(base_dir=self.base)
        self.legacy = self.base.parent / "inventory.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_slugify(self):
        self.assertEqual(slugify("Canned Goods"), "canned-goods")
        self.assertEqual(slugify("  Aisle 5 - Dairy!! "), "aisle-5-dairy")
        self.assertEqual(slugify(""), "database")
        self.assertEqual(slugify("---"), "database")

    def test_display_label(self):
        self.assertEqual(display_label("canned-goods"), "Canned goods")
        self.assertEqual(display_label("default"), "Default")

    def test_open_creates_labeled_file(self):
        db = self.reg.open("Beverages")
        db.record_scan("012000161155", {"title": "Water",
                                        "lookup_status": "found"},
                       ["upcitemdb"], 1)
        db.close()
        self.assertTrue((self.base / "beverages.db").is_file())

    def test_labels_are_independent(self):
        a = self.reg.open("Aisle 1")
        a.record_scan("012000161155", {"title": "Water",
                                       "lookup_status": "found"},
                      ["upcitemdb"], 2)
        a.close()
        b = self.reg.open("Aisle 2")
        self.assertIsNone(b.get("012000161155"))
        b.record_scan("012000161155", {"title": "Water",
                                       "lookup_status": "found"},
                      ["upcitemdb"], 1)
        b.close()
        reopened = self.reg.open("Aisle 1")
        self.assertEqual(reopened.get("012000161155")["quantity_on_hand"], 2)
        reopened.close()

    def test_list_labels_and_stats(self):
        for label in ("Beverages", "Canned Goods"):
            db = self.reg.open(label)
            db.record_scan("012000161155", {"lookup_status": "found"}, [], 1)
            db.close()
        labels = self.reg.list_labels()
        self.assertIn("Beverages", labels)
        self.assertIn("Canned goods", labels)
        totals = dict(self.reg.total_stats())
        self.assertEqual(totals["Beverages"]["products"], 1)

    def test_legacy_inventory_db_is_default(self):
        legacy = InventoryDB(str(self.legacy))
        legacy.record_scan("036000291452", {"title": "Cereal",
                                            "lookup_status": "found"}, [], 3)
        legacy.close()
        self.assertTrue(self.reg.exists(DEFAULT_DATABASE_LABEL))
        self.assertIn("Default", self.reg.list_labels())
        db = self.reg.open(DEFAULT_DATABASE_LABEL)
        self.assertEqual(db.path, str(self.legacy))
        self.assertEqual(db.get("036000291452")["quantity_on_hand"], 3)
        db.close()

    def test_default_created_when_no_legacy_file(self):
        db = self.reg.default_db()
        db.close()
        self.assertTrue((self.base / "default.db").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
