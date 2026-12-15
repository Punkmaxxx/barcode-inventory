"""Offline unit tests: python3 -m unittest test_inventory -v
(or plain: python3 test_inventory.py)"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import inventory_db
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

    def test_clear_all_removes_entries_but_keeps_database(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 2)
        self.db.record_scan("036000291452", {"lookup_status": "found"}, [], 1)
        self.assertEqual(self.db.stats()["products"], 2)
        self.assertEqual(self.db.clear_all(), 2)
        self.assertEqual(self.db.stats()["products"], 0)
        self.assertEqual(self.db.all_products(), [])
        self.assertEqual(self.db.clear_all(), 0)  # already empty
        # database is still usable afterwards
        rec = self.db.record_scan("012000161155", {"lookup_status": "found"}, [], 1)
        self.assertEqual(rec["quantity_on_hand"], 1)

    def test_update_fields_edits_and_clears(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 2)
        rec = self.db.update_fields("012000161155", {
            "title": "Edited Water", "brand": "", "lowest_price": "1.25",
            "highest_price": "", "quantity_on_hand": "7",
            "description": "Changed", "unknown_col": "x",
            "lookup_status": "not_found",  # read-only: must be ignored
        })
        self.assertEqual(rec["title"], "Edited Water")
        self.assertEqual(rec["brand"], "")           # explicit clear works
        self.assertAlmostEqual(rec["lowest_price"], 1.25)
        self.assertIsNone(rec["highest_price"])      # blank price -> NULL
        self.assertEqual(rec["quantity_on_hand"], 7)
        self.assertEqual(rec["description"], "Changed")
        self.assertEqual(rec["lookup_status"], "found")      # untouched
        self.assertEqual(rec["manufacturer"], "Acme Inc")    # untouched

    def test_update_fields_validation(self):
        self.db.record_scan("012000161155", dict(self.SAMPLE), ["upcitemdb"], 2)
        with self.assertRaises(ValueError):
            self.db.update_fields("012000161155", {"lowest_price": "abc"})
        with self.assertRaises(ValueError):
            self.db.update_fields("012000161155", {"quantity_on_hand": "two"})
        rec = self.db.update_fields("012000161155", {"quantity_on_hand": -5})
        self.assertEqual(rec["quantity_on_hand"], 0)  # clamps like set_quantity
        self.assertEqual(rec["title"], "Test Water 1L")  # nothing else changed

    def test_update_fields_missing_code(self):
        self.assertIsNone(self.db.update_fields("000000000000",
                                                {"title": "X"}))
        self.assertIsNone(self.db.get("000000000000"))  # must not insert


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

    def test_delete_labeled_database(self):
        db = self.reg.open("Chips")
        db.record_scan("012000161155", {"title": "Chips",
                                        "lookup_status": "found"}, [], 2)
        db.close()
        self.assertTrue(self.reg.exists("Chips"))
        ok, message = self.reg.delete("Chips")
        self.assertTrue(ok)
        self.assertIn("Chips", message)
        self.assertFalse(self.reg.exists("Chips"))
        self.assertFalse((self.base / "chips.db").exists())
        self.assertNotIn("Chips", self.reg.list_labels())
        # recreating the label after deletion gives a fresh empty database
        fresh = self.reg.open("Chips")
        self.assertEqual(fresh.stats()["products"], 0)
        fresh.close()

    def test_delete_default_database_refused(self):
        db = self.reg.default_db()
        db.record_scan("012000161155", {"lookup_status": "found"}, [], 1)
        db.close()
        ok, message = self.reg.delete(DEFAULT_DATABASE_LABEL)
        self.assertFalse(ok)
        self.assertIn("protected", message)
        self.assertTrue(self.reg.exists(DEFAULT_DATABASE_LABEL))
        db = self.reg.open(DEFAULT_DATABASE_LABEL)
        self.assertEqual(db.stats()["products"], 1)
        db.close()

    def test_delete_missing_database_refused(self):
        ok, message = self.reg.delete("No Such Aisle")
        self.assertFalse(ok)
        self.assertIn("No database", message)

    def test_delete_removes_sqlite_sidecars(self):
        db = self.reg.open("Chips")
        db.record_scan("012000161155", {"lookup_status": "found"}, [], 1)
        db.close()
        base = self.base / "chips.db"
        sidecars = [Path(str(base) + "-wal"), Path(str(base) + "-shm")]
        for p in sidecars:
            p.write_bytes(b"stub")
        ok, _ = self.reg.delete("Chips")
        self.assertTrue(ok)
        self.assertFalse(base.exists())
        for p in sidecars:
            self.assertFalse(p.exists())

    def test_order_defaults_to_alphabetical(self):
        for label in ("Produce", "Chips", "Beverages"):
            db = self.reg.open(label)
            db.close()
        self.assertEqual(self.reg.list_labels(),
                         ["Beverages", "Chips", "Produce"])

    def test_set_order_persists_across_registry_instances(self):
        for label in ("Produce", "Chips", "Beverages"):
            db = self.reg.open(label)
            db.close()
        self.reg.set_order(["Produce", "Beverages", "Chips"])
        self.assertEqual(self.reg.list_labels(),
                         ["Produce", "Beverages", "Chips"])
        reopened = DatabaseRegistry(base_dir=self.base)
        self.assertEqual(reopened.list_labels(),
                         ["Produce", "Beverages", "Chips"])

    def test_order_skips_missing_and_appends_new_labels(self):
        for label in ("Produce", "Chips"):
            db = self.reg.open(label)
            db.close()
        self.reg.set_order(["Vanished", "Produce"])
        self.assertEqual(self.reg.list_labels(), ["Produce", "Chips"])
        db = self.reg.open("Beverages")
        db.close()
        self.assertEqual(self.reg.list_labels(),
                         ["Produce", "Beverages", "Chips"])

    def test_rename_database_moves_file_and_keeps_data(self):
        db = self.reg.open("Chips")
        db.record_scan("012000161155", {"title": "Chips",
                                        "lookup_status": "found"}, [], 2)
        db.close()
        self.assertTrue(self.reg.exists("Chips"))
        ok, message = self.reg.rename("Chips", "Snack Aisle")
        self.assertTrue(ok)
        self.assertIn("Snack aisle", message)
        self.assertFalse((self.base / "chips.db").exists())
        self.assertTrue((self.base / "snack-aisle.db").is_file())
        self.assertEqual(self.reg.list_labels(), ["Snack aisle"])
        db = self.reg.open("Snack Aisle")
        self.assertEqual(db.stats()["products"], 1)
        self.assertEqual(db.get("012000161155")["quantity_on_hand"], 2)
        db.close()

    def test_rename_keeps_position_in_saved_order(self):
        for label in ("Produce", "Chips", "Beverages"):
            db = self.reg.open(label)
            db.close()
        self.reg.set_order(["Produce", "Chips", "Beverages"])
        ok, _ = self.reg.rename("Chips", "Snacks")
        self.assertTrue(ok)
        self.assertEqual(self.reg.list_labels(),
                         ["Produce", "Snacks", "Beverages"])

    def test_rename_refusals(self):
        for label in ("Chips", "Produce"):
            db = self.reg.open(label)
            db.close()
        self.assertFalse(self.reg.rename("Chips", "")[0])
        self.assertFalse(self.reg.rename("Chips", "Produce")[0])    # collision
        self.assertFalse(self.reg.rename("Missing", "X")[0])
        self.assertFalse(self.reg.rename(DEFAULT_DATABASE_LABEL, "X")[0])
        self.assertFalse(self.reg.rename("Chips", "Chips")[0])      # unchanged
        self.assertTrue((self.base / "chips.db").is_file())         # untouched
        self.assertTrue((self.base / "produce.db").is_file())

    def test_delete_prunes_saved_order(self):
        for label in ("Produce", "Chips"):
            db = self.reg.open(label)
            db.close()
        self.reg.set_order(["Chips", "Produce"])
        ok, _ = self.reg.delete("Chips")
        self.assertTrue(ok)
        self.assertEqual(self.reg.list_labels(), ["Produce"])
        db = self.reg.open("Chips")   # recreated labels land after ordered ones
        db.close()
        self.assertEqual(self.reg.list_labels(), ["Produce", "Chips"])

    def test_copy_creates_numbered_clone(self):
        db = self.reg.open("Chips")
        db.record_scan("012000161155", {"title": "Chips",
                                        "lookup_status": "found"}, [], 2)
        db.close()
        self.assertEqual(self.reg.copy_target("Chips"), "Chips 2")
        ok, message = self.reg.copy("Chips")
        self.assertTrue(ok)
        self.assertIn("Chips 2", message)
        self.assertTrue((self.base / "chips-2.db").is_file())
        clone = self.reg.open("Chips 2")
        self.assertEqual(clone.stats()["products"], 1)
        self.assertEqual(clone.stats()["units"], 2)
        self.assertEqual(clone.get("012000161155")["quantity_on_hand"], 2)
        # the clone is independent from the original
        clone.record_scan("036000291452", {"lookup_status": "found"}, [], 1)
        clone.close()
        orig = self.reg.open("Chips")
        self.assertEqual(orig.stats()["products"], 1)
        orig.close()
        # next copy increments the number
        self.assertEqual(self.reg.copy_target("Chips"), "Chips 3")
        self.assertTrue(self.reg.copy("Chips")[0])
        self.assertTrue((self.base / "chips-3.db").is_file())

    def test_copy_numbered_source_continues_numbering(self):
        for label in ("Chips", "Chips 2"):
            db = self.reg.open(label)
            db.close()
        self.assertEqual(self.reg.copy_target("Chips 2"), "Chips 3")

    def test_copy_default_and_order_placement(self):
        db = self.reg.default_db()
        db.record_scan("012000161155", {"lookup_status": "found"}, [], 1)
        db.close()
        db = self.reg.open("Produce")
        db.close()
        self.reg.set_order(["Default", "Produce"])
        ok, message = self.reg.copy("Default")
        self.assertTrue(ok)
        self.assertIn("Default 2", message)
        self.assertTrue(self.reg.exists("Default 2"))
        # placed right after its source in the saved order
        self.assertEqual(self.reg.list_labels(),
                         ["Default", "Default 2", "Produce"])
        clone = self.reg.open("Default 2")
        self.assertEqual(clone.stats()["products"], 1)
        clone.close()

    def test_copy_missing_database_refused(self):
        ok, message = self.reg.copy("Ghost")
        self.assertFalse(ok)
        self.assertIn("No database", message)


class TestLookupChain(unittest.TestCase):
    """Offline tests for the linear provider chain (providers are faked)."""

    def setUp(self):
        self._saved = inventory_db.PROVIDERS

    def tearDown(self):
        inventory_db.PROVIDERS = self._saved

    def _fake(self, *outcomes):
        """Install fake providers; returns the list of (name, code) calls."""
        calls = []

        def make(name, outcome):
            def provider(code):
                calls.append((name, code))
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            return provider

        inventory_db.PROVIDERS = [
            (f"p{i + 1}", make(f"p{i + 1}", outcome))
            for i, outcome in enumerate(outcomes)]
        return calls

    def test_linear_fallback_first_hit_wins(self):
        calls = self._fake(
            ("not_found", {}),
            ("found", {"title": "Widget", "brand": "Acme"}),
            ("found", {"title": "MUST NOT BE CALLED"}),
        )
        info, hits, had_error = inventory_db.lookup_chain("012000161155")
        self.assertEqual(info["lookup_status"], "found")
        self.assertEqual(info["title"], "Widget")
        self.assertEqual(hits, ["p2"])
        self.assertFalse(had_error)
        self.assertEqual([c[0] for c in calls], ["p1", "p2"])  # p3 skipped

    def test_network_error_skips_on_to_next_provider(self):
        calls = self._fake(
            OSError("offline"),
            ("found", {"title": "Recovered"}),
        )
        info, hits, had_error = inventory_db.lookup_chain("012000161155")
        self.assertEqual(info["lookup_status"], "found")
        self.assertEqual(hits, ["p2"])
        self.assertTrue(had_error)   # tells the queue worker retries happened
        self.assertEqual([c[0] for c in calls], ["p1", "p2"])

    def test_all_not_found_is_clean(self):
        calls = self._fake(("not_found", {}), ("not_found", {}),
                           ("not_found", {}))
        info, hits, had_error = inventory_db.lookup_chain("012000161155")
        self.assertEqual(info, {"lookup_status": "not_found"})
        self.assertEqual(hits, [])
        self.assertFalse(had_error)
        self.assertEqual(len(calls), 3)

    def test_chain_stops_early_when_connection_is_down(self):
        calls = self._fake(OSError("dns"), OSError("dns"),
                           ("found", {"title": "Never reached"}))
        info, hits, had_error = inventory_db.lookup_chain("012000161155")
        self.assertEqual(info["lookup_status"], "not_found")
        self.assertEqual(hits, [])
        self.assertTrue(had_error)
        self.assertEqual(len(calls), 2)   # stopped after two straight errors

    def test_error_then_clean_answer_resets_error_streak(self):
        calls = self._fake(OSError("flaky"), ("not_found", {}),
                           ("found", {"title": "Third"}))
        info, hits, had_error = inventory_db.lookup_chain("012000161155")
        self.assertEqual(info["title"], "Third")
        self.assertEqual(hits, ["p3"])
        self.assertTrue(had_error)
        self.assertEqual(len(calls), 3)

    def test_real_provider_order_and_names(self):
        inventory_db.PROVIDERS = self._saved
        names = [name for name, _ in inventory_db.PROVIDERS]
        self.assertEqual(names, [
            "openfoodfacts", "openbeautyfacts", "openpetfoodfacts",
            "openproductsfacts", "upcitemdb", "opengtindb", "openlibrary"])
        self.assertEqual(len(names), len(set(names)))

    def test_parse_opengtindb(self):
        ok_text = ("\nerror=0\n---\nname=Test Water\n"
                   "detailname=Test Water 1L\nvendor=Acme\n"
                   "maincat=Beverages\nsubcat=Water\ndescr=Tasty\n")
        parsed = inventory_db.parse_opengtindb(ok_text)
        self.assertEqual(parsed["title"], "Test Water 1L")
        self.assertEqual(parsed["brand"], "Acme")
        self.assertEqual(parsed["category"], "Beverages > Water")
        self.assertIsNone(inventory_db.parse_opengtindb("\nerror=5\n---\n"))
        self.assertIsNone(inventory_db.parse_opengtindb("\nerror=0\n---\n"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
