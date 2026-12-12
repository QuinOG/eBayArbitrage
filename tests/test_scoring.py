import unittest
from unittest import mock

import config
import market_comps
import prices
import scanner

FIXTURE = {
    ("cpu", "Core i7-8700"): {"value": 60.0, "sales": 10, "confidence": "high", "kind": "exact"},
    ("cpu", "Core i5-8500"): {"value": 30.0, "sales": 10, "confidence": "high", "kind": "exact"},
    ("cpu", "Ryzen 5 3600"): {"value": 70.0, "sales": 10, "confidence": "high", "kind": "exact"},
    ("mobo", "MSI B450 TOMAHAWK MAX"): {"value": 80.0, "sales": 1, "confidence": "low", "kind": "exact"},
    ("mobo", "B660M"): {"value": 85.0, "sales": 5, "confidence": "high", "kind": "fallback"},
    ("ram", "DDR4 Desktop 16GB"): {"value": 50.0, "sales": 5, "confidence": "high", "kind": "fallback"},
    ("gpu", "RTX 3060 12GB"): {"value": 300.0, "sales": 20, "confidence": "high", "kind": "exact"},
    ("mobo", "B550"): {"value": 80.0, "sales": 30, "confidence": "high", "kind": "fallback"},
    ("cpu", "Ryzen 5 5600X"): {"value": 120.0, "sales": 10, "confidence": "high", "kind": "exact"},
}
SEARCH = {s["name"]: s for s in config.SEARCHES}


class ScoringTest(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.dict(prices.PRICES, FIXTURE, clear=True),
            mock.patch.object(config, "SALES_TAX_RATE", 0.10),
            mock.patch.object(config, "TAX_ON_SHIPPING", True),
            mock.patch.object(config, "MIN_PROFIT", 20.0),
            mock.patch.object(config, "ACTIVE_BIN_ENABLED", False),
            mock.patch.object(config, "ALLOW_PRICES_CSV_FALLBACK", False),
            mock.patch.object(market_comps, "COMPS_FILE", "__nonexistent_comps__.csv"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def score(self, search, title, price, shipping, **extra):
        return scanner.score_listing({"title": title, "price": price, "shipping": shipping, **extra}, SEARCH[search])

    def test_profit_math(self):
        result = self.score("CPU", "Intel Core i7-8700 3.20GHz 6-Core LGA1151 Desktop Processor", 40, 10)
        self.assertEqual(result["tax"], 5.0)
        self.assertNotIn("total_cost", result)  # current behavior, see report
        self.assertEqual(result["price"] + result["shipping"] + result["tax"], 55.0)
        self.assertEqual(result["parts_value"], 60.0)
        self.assertEqual(result["profit"], 5.0)
        self.assertIs(result["spread_is_deal"], False)
        self.assertIs(result["is_deal"], False)
        self.assertEqual(result["confidence"], "high")

    def test_tax_without_shipping(self):
        with mock.patch.object(config, "TAX_ON_SHIPPING", False):
            result = self.score("CPU", "Intel Core i7-8700 3.20GHz 6-Core LGA1151 Desktop Processor", 40, 10)
        self.assertEqual(result["tax"], 4.0)

    def test_deal_threshold(self):
        result = self.score("CPU", "Intel Core i7-8700 3.20GHz 6-Core LGA1151 Desktop Processor", 20, 0)
        self.assertEqual(result["profit"], 38.0)
        self.assertIs(result["spread_is_deal"], True)
        # A dollar spread alone never qualifies: no dated comps, no seller working claim.
        self.assertIs(result["is_deal"], False)
        self.assertIn("no_market_data", result["deal_decision"]["reasons"])

    def test_lot_multiplier(self):
        result = self.score("CPU", "Lot of 5 Intel Core i5-8500 3.0GHz SR3XE LGA1151 CPU", 40, 0)
        self.assertEqual(result["parts_value"], 150.0)
        self.assertTrue(any("Lot of 5" in flag for flag in result["flags"]))

    def test_manual_cpu_lot_multiplier(self):
        listing = {"title": "Lot of 5 Intel Core i5-8500 3.0GHz SR3XE LGA1151 CPU", "price": 99, "shipping": 8.5}
        result = scanner.score_listing(listing, scanner.MANUAL_SEARCH)
        cpu = next(part for part in result["parts"] if part["part"] == "cpu")
        self.assertEqual(cpu["value"], 150.0)
        self.assertTrue(any("Lot of 5" in flag for flag in result["flags"]))
        self.assertEqual(result["confidence"], "low")

    def test_manual_lot_with_board_is_not_multiplied(self):
        listing = {"title": "Lot of 2 Intel Core i5-8500 + MSI B450 TOMAHAWK MAX", "price": 99, "shipping": 8.5}
        result = scanner.score_listing(listing, scanner.MANUAL_SEARCH)
        cpu = next(part for part in result["parts"] if part["part"] == "cpu")
        self.assertEqual(cpu["value"], 30.0)
        self.assertFalse(any("Lot of" in flag for flag in result["flags"]))

    def test_unknown_shipping(self):
        result = self.score("CPU", "Intel Core i7-8700 3.20GHz 6-Core LGA1151 Desktop Processor", 40, None)
        self.assertEqual(result["shipping"], 0.0)
        self.assertTrue(any("Shipping cost unknown" in flag for flag in result["flags"]))

    def test_unidentified_cpu(self):
        result = self.score("CPU", "Intel Core i5 10th Gen Processor Desktop CPU", 40, 0)
        self.assertEqual(result["parts"], [])
        self.assertEqual(result["parts_value"], 0)
        self.assertEqual(result["confidence"], "low")
        self.assertEqual(result["missing"][0]["part"], "cpu")

    def test_low_confidence_part(self):
        result = self.score("Combo", "MSI B450 TOMAHAWK MAX + AMD Ryzen 5 3600 + 16GB DDR4 3200 Combo", 40, 0)
        board = next(part for part in result["parts"] if part["part"] == "mobo")
        self.assertEqual(board["value"], 80.0)
        self.assertEqual(result["confidence"], "low")

    def test_chipset_fallback(self):
        result = self.score("Combo", "Intel i5-12400F + B660M Motherboard + 16GB DDR4 Bundle", 40, 0)
        board = next(part for part in result["parts"] if part["part"] == "mobo")
        self.assertEqual(board["priced_as"], "B660M")
        self.assertEqual(board["kind"], "fallback")
        self.assertTrue(any("average B660M board" in flag for flag in result["flags"]))

    def test_gpu(self):
        result = self.score("Desktop", "Custom Gaming PC Ryzen 5 3600 RTX 3060 12GB 32GB DDR4", 40, 0)
        gpu = next(part for part in result["parts"] if part["part"] == "gpu")
        self.assertEqual(gpu["model"], "RTX 3060 12GB")
        self.assertEqual(gpu["value"], 300.0)

    def test_damaged_title(self):
        result = self.score("CPU", "Intel Core i7-8700 - Untested, For Parts", 40, 0)
        self.assertTrue(any("damaged or untested" in flag for flag in result["flags"]))
        self.assertEqual(result["confidence"], "low")

    def test_untested_for_parts_is_low(self):
        result = self.score("CPU", "Intel Core i7-8700 - Untested, For Parts", 20, 0)
        self.assertEqual(result["confidence"], "low")

    def test_missing_board_is_low(self):
        result = self.score("Combo", "AMD Ryzen 5 3600 CPU and 16GB DDR4 RAM Combo", 40, 0)
        self.assertIn("mobo", [part["part"] for part in result["missing"]])
        self.assertEqual(result["confidence"], "low")

    def test_unknown_shipping_is_low(self):
        result = self.score("CPU", "Intel Core i7-8700", 40, None)
        self.assertEqual(result["confidence"], "low")

    def test_lot_is_low(self):
        result = self.score("CPU", "Lot of 5 Intel Core i5-8500 3.0GHz SR3XE LGA1151 CPU", 40, 0)
        self.assertEqual(result["confidence"], "low")

    def test_chipset_fallback_is_low(self):
        result = self.score("Combo", "Intel i5-12400F + B660M Motherboard + 16GB DDR4 Bundle", 40, 0)
        self.assertEqual(result["confidence"], "low")

    def test_full_board_name_fallback_is_low(self):
        result = self.score("Combo", "MSI B550 GAMING PLUS Ryzen 5 5600X Combo", 40, 0)
        board = next(part for part in result["parts"] if part["part"] == "mobo")
        self.assertEqual(board["priced_as"], "B550")
        self.assertEqual(result["confidence"], "low")
        self.assertTrue(any("priced as an average B550 board" in flag for flag in result["flags"]))

    def test_description_junk_is_low(self):
        result = self.score("CPU", "Intel Core i7-8700", 40, 0, description=["Sold as-is"])
        self.assertEqual(result["confidence"], "low")

    def test_clean_listing_stays_high(self):
        result = self.score("CPU", "Intel Core i7-8700", 40, 5)
        self.assertEqual(result["confidence"], "high")

    def assert_title_excludes(self, result, part, name):
        self.assertNotIn(part, [entry["part"] for entry in result["parts"]])
        self.assertTrue(any(f"{name} isn't included" in flag for flag in result["flags"]))
        self.assertEqual(result["confidence"], "low")

    def assert_accessory(self, result):
        """Boxes and coolers sold on their own are caught before any part is priced."""
        self.assertEqual(result["parts"], [])
        self.assertTrue(any("accessory or an empty box" in flag for flag in result["flags"]))
        self.assertEqual(result["confidence"], "low")

    def test_box_only_no_cpu(self):
        result = self.score("CPU", "Intel Core i7-8700 box only no CPU", 40, 0)
        self.assert_accessory(result)

    def test_contact_frame_is_accessory(self):
        result = self.score("CPU", "Intel Core i9-13900K Contact Frame for LGA1700", 10, 0)
        self.assert_accessory(result)
        self.assertEqual(result["parts_value"], 0)

    def test_delidded_cpu_still_valued(self):
        result = self.score("CPU", "Intel Core i7-8700 delidded with contact frame", 40, 0)
        self.assertEqual(result["parts_value"], 60.0)

    def test_x2_is_a_lot(self):
        single = self.score("CPU", "Intel Core i5-8500 3.0GHz LGA1151 CPU", 40, 0)
        pair = self.score("CPU", "Intel Core i5-8500 3.0GHz LGA1151 CPU x2", 40, 0)
        self.assertEqual(pair["parts_value"], single["parts_value"] * 2)
        self.assertTrue(any("Lot of 2" in flag for flag in pair["flags"]))

    def test_2x_gpu_name_is_not_a_lot(self):
        result = self.score("GPU", "MSI GeForce RTX 3060 Ventus 2X 12G", 200, 0)
        self.assertFalse(any("Lot of" in flag for flag in result["flags"]))

    def test_empty_cpu_box(self):
        result = self.score("CPU", "Intel Core i7-8700 Empty Box", 40, 0)
        self.assert_accessory(result)

    def test_cpu_cooler_only(self):
        result = self.score("CPU", "Intel Core i7-8700 cooler only", 40, 0)
        self.assert_accessory(result)

    def test_combo_no_ram(self):
        result = self.score("Combo", "MSI B450 TOMAHAWK MAX + Ryzen 5 3600 Combo, no RAM", 40, 0)
        self.assertEqual({entry["part"] for entry in result["parts"]}, {"cpu", "mobo"})
        self.assert_title_excludes(result, "ram", "RAM")

    def test_combo_ram_not_included(self):
        result = self.score("Combo", "MSI B450 TOMAHAWK MAX + Ryzen 5 3600, RAM not included", 40, 0)
        self.assertEqual({entry["part"] for entry in result["parts"]}, {"cpu", "mobo"})
        self.assert_title_excludes(result, "ram", "RAM")

    def test_desktop_without_gpu(self):
        result = self.score("Desktop", "Gaming PC Ryzen 5 3600 16GB DDR4 without GPU", 40, 0)
        self.assert_title_excludes(result, "gpu", "GPU")

    def test_cpu_with_no_cpu_cooler(self):
        result = self.score("CPU", "Intel Core i7-8700 no CPU cooler", 40, 0)
        self.assertIn("cpu", [entry["part"] for entry in result["parts"]])
        self.assertFalse(any("isn't included" in flag for flag in result["flags"]))

    def test_cpu_without_cooler_or_box(self):
        result = self.score("CPU", "Intel Core i7-8700 without cooler, no box", 40, 0)
        self.assertIn("cpu", [entry["part"] for entry in result["parts"]])
        self.assertFalse(any("isn't included" in flag for flag in result["flags"]))

    def test_combo_without_exclusions(self):
        result = self.score("Combo", "MSI B450 TOMAHAWK MAX + Ryzen 5 3600 + 16GB DDR4 3200 Combo", 40, 0)
        self.assertEqual({entry["part"] for entry in result["parts"]}, {"cpu", "mobo", "ram"})
        self.assertFalse(any("isn't included" in flag for flag in result["flags"]))

    def test_multiple_cpu_models(self):
        model, problem = scanner.find_part("cpu", "i7-8700 and i5-8500")
        self.assertIsNone(model)
        self.assertIn("several CPU models", problem)

    def test_cpu_models_across_families(self):
        model, problem = scanner.find_part("cpu", "Intel i7-8700 or Ryzen 5 5600X")
        self.assertIsNone(model)
        self.assertIn("several CPU models", problem)
        self.assertIn("Core i7-8700", problem)
        self.assertIn("Ryzen 5 5600X", problem)

    def test_cpu_overlapping_xeon_model(self):
        self.assertEqual(scanner.find_part("cpu", "Intel Xeon E5645 2.4GHz"), ("Xeon E5645", None))

    def test_cpu_reordered_ryzen_model(self):
        self.assertEqual(scanner.find_part("cpu", "AMD 5800X Ryzen 7 CPU"), ("Ryzen 7 5800X", None))

    def test_ambiguous_cpu_specifics_block_description(self):
        result = self.score("CPU", "Intel Core CPU", 40, 0,
                            specifics=["Processor: i7-8700 or i5-8500"],
                            description=["Ryzen 5 5600X"])
        self.assertNotIn("cpu", [part["part"] for part in result["parts"]])
        self.assertTrue(any("several CPU models" in flag for flag in result["flags"]))

    def test_price_lookup_fallback_and_unknown(self):
        row = prices.lookup("mobo", "MSI B660M MORTAR")
        self.assertEqual(row, {**FIXTURE[("mobo", "B660M")], "priced_as": "B660M"})
        self.assertIsNone(prices.lookup("cpu", "Core i9-99999"))
