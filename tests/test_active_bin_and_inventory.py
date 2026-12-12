import os
import tempfile
import unittest

import active_bin
import inventory
from tests.inventory_fixtures import with_decision


class TestActiveBinAlgorithm(unittest.TestCase):
    def test_title_matching_rejects_junk_combos_and_wrong_variants(self):
        self.assertTrue(active_bin.title_matches_model("mobo", "ASUS H310I-PLUS R2.0", "ASUS PRIME H310I-PLUS R2.0 Mini-ITX Motherboard"))
        self.assertFalse(active_bin.title_matches_model("mobo", "ASUS H310I-PLUS R2.0", "ASUS PRIME H310I-PLUS R2.0 + Intel i5-9400 CPU Combo"))
        self.assertFalse(active_bin.title_matches_model("mobo", "ASUS H310I-PLUS R2.0", "ASUS PRIME H310I-PLUS R2.0 For Parts Untested"))
        self.assertTrue(active_bin.title_matches_model("cpu", "Core i5-9400", "Intel Core i5-9400 2.9GHz 6-Core LGA1151 CPU"))
        self.assertFalse(active_bin.title_matches_model("cpu", "Core i5-9400", "Intel Core i5-9400F 2.9GHz CPU"))
        self.assertFalse(active_bin.title_matches_model("gpu", "RTX 3060 12GB", "MSI GeForce RTX 3060 Ti 8GB"))
        self.assertTrue(active_bin.title_matches_model("gpu", "RTX 3060 12GB", "MSI GeForce RTX 3060 Ventus 2X 12GB GDDR6"))

    def test_strict_bin_floor_trims_lowest_outlier_and_discounts_15_percent(self):
        # 6 comps: $15 broken outlier + 5 real listings ($89, $90, $95, $103, $112)
        res = active_bin.compute_strict_bin_value([15.0, 89.0, 90.0, 95.0, 103.0, 112.0], discount=0.15, top_n=6, min_comps=3)
        self.assertIsNotNone(res)
        # Lowest ($15) trimmed -> bucket [89, 90, 95, 103, 112], 33rd pct index = 1 -> $90.00 * 0.85 = $76.50
        self.assertEqual(res["raw_floor"], 90.0)
        self.assertEqual(res["value"], 76.5)
        self.assertEqual(res["confidence"], "high")
        self.assertEqual(res["sales"], 6)

    def test_strict_bin_returns_none_below_min_comps(self):
        self.assertIsNone(active_bin.compute_strict_bin_value([80.0, 90.0], min_comps=3))

    def test_sqlite_cache_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "bin_cache.db")
            rec = active_bin.compute_strict_bin_value([80.0, 85.0, 90.0, 95.0, 100.0])
            rec["priced_as"] = "ASUS H310I-PLUS R2.0"
            active_bin.save_cached("mobo", "ASUS H310I-PLUS R2.0", rec, db_path=db)
            loaded = active_bin.get_cached("mobo", "ASUS H310I-PLUS R2.0", db_path=db, ttl_days=7)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["value"], rec["value"])
            self.assertEqual(loaded["kind"], "active_bin")


class TestInventoryAndRecommendations(unittest.TestCase):
    def test_inventory_crud_and_ddr4_build_suggestions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "inv.json")
            item = inventory.add_item({
                "category": "ram",
                "name": "DDR4 3200 16GB Stick",
                "quantity": 4,
                "unit_cost": 15.0,
            }, path=path)
            self.assertEqual(item["ram_type"], "DDR4")
            self.assertEqual(item["capacity_gb"], 16)
            self.assertEqual(item["speed_mhz"], 3200)

            items = inventory.load_inventory(path)
            summary = inventory.summarize_inventory(items)
            self.assertEqual(summary["total_units"], 4)
            self.assertEqual(summary["ram_gb"]["DDR4"], 64)
            self.assertEqual(summary["total_cost"], 60.0)

            builds = inventory.suggest_builds(items)
            self.assertGreaterEqual(len(builds), 3)
            self.assertTrue(any("Can build 2x" in b["tier"] for b in builds))
            self.assertTrue(any("64GB" in b["title"] for b in builds))

            # Purchase matching against a RAM-less DDR4 combo
            listings = [{
                "title": "Ryzen 5 5600 + MSI B550M PRO-VDH WIFI Combo",
                "listing_url": "https://www.ebay.com/itm/123456789012",
                "search": "Combo",
                "price": 150.0,
                "shipping": 0.0,
                "tax": 11.25,
                "parts_value": 180.0,
                "profit": 18.75,
                "confidence": "high",
                "post_date": "1 hr ago",
                "parts": [{"part": "cpu"}, {"part": "mobo"}],
                "flags": ["Listing says the RAM isn't included. Counted as $0."],
            }]
            # Without an eligible, unexpired deal decision nothing is recommended.
            self.assertEqual(inventory.suggest_purchases(items, listings), [])
            recs = inventory.suggest_purchases(items, [with_decision(listings[0])])
            self.assertEqual(len(recs), 1)
            self.assertIn("DDR4", recs[0]["reasons"][0])

            self.assertTrue(inventory.delete_item(item["id"], path=path))
            self.assertEqual(inventory.load_inventory(path), [])


if __name__ == "__main__":
    unittest.main()
