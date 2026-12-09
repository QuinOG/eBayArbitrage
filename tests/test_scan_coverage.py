import unittest
from unittest import mock

import config
import prices
import scanner


class ComboFilterTest(unittest.TestCase):
    def test_ddr3_sources_and_old_platform_without_ram(self):
        for listing in [
            {"title": "CPU motherboard 16GB DDR3 combo"},
            {"title": "CPU board combo", "specifics": ["Memory Type: DDR3 SDRAM"]},
            {"title": "CPU board combo", "description": ["Included: 16GB PC3-12800"]},
            {"title": "Intel Core i7-4770 + ASUS Z87-A combo"},
            {"title": "MSI Z97 GAMING 5 motherboard combo, no RAM"},
        ]:
            with self.subTest(listing=listing):
                self.assertTrue(scanner.ddr3_combo(listing))

    def test_modern_unknown_and_compatibility_mentions_stay(self):
        for listing in [
            {"title": "Ryzen 5 5600 + B550 16GB DDR4 combo"},
            {"title": "Core i7 motherboard combo"},
            {"title": "Ryzen 5 5600 + B550 combo", "description": ["Does not support DDR3."]},
            {"title": "CPU combo with GDDR3 graphics card"},
            {"title": "Ryzen 5 5600 + B550 DDR4 combo", "description": ["My old PC used DDR3."]},
        ]:
            with self.subTest(listing=listing):
                self.assertFalse(scanner.ddr3_combo(listing))

    @mock.patch("ebay_api.save_details_cache")
    @mock.patch("ebay_api.get_details")
    @mock.patch("ebay_api.search_listings")
    def test_scan_filters_before_and_after_details_and_reports_counts(self, search, details, save):
        search.return_value = [
            {"item_id": "1", "title": "Intel Core i7-4770 combo", "price": 100, "shipping": 0},
            {"item_id": "2", "title": "CPU motherboard combo", "price": 100, "shipping": 0},
            {"item_id": "3", "title": "Ryzen 5 5600 + B550 16GB DDR4 combo", "price": 100, "shipping": 0},
        ]
        details.side_effect = lambda item: {"specifics": ["Memory Type: DDR3"] if item == "2" else
                                           ["Memory Type: DDR4"], "description": []}
        combo = next(s for s in config.SEARCHES if s["name"] == "Combo")
        reports = []
        with mock.patch.object(config, "SEARCHES", [combo]):
            rows, errors = scanner.scan_all(reports=reports)
        self.assertEqual([row["item_id"] for row in rows], ["3"])
        self.assertEqual(reports[0]["excluded_ddr3"], 2)
        self.assertEqual(reports[0]["analyzed"], 1)
        self.assertEqual(details.call_count, 2)
        self.assertEqual(search.call_args.kwargs["age_hours"], 720)
        self.assertTrue(search.call_args.kwargs["paginate"])


class DisputedPriceTest(unittest.TestCase):
    def test_4090_reference_is_withheld_in_all_price_entry_points(self):
        self.assertIsNone(prices.lookup("gpu", "RTX 4090"))
        self.assertEqual(scanner.price_text("gpu", "RTX 4090 24GB")["kind"], "no data")
        gpu_search = next(s for s in config.SEARCHES if s["name"] == "GPU")
        result = scanner.score_listing({"title": "NVIDIA RTX 4090 24GB", "price": 900, "shipping": 0}, gpu_search)
        self.assertEqual(result["parts_value"], 0)
        self.assertEqual(result["confidence"], "low")
        self.assertTrue(any("reference withheld" in flag for flag in result["flags"]))
