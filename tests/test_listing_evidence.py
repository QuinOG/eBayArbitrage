"""Buyer contracts: mentioning a component does not put it in the box."""
import json
from pathlib import Path
import unittest
from unittest import mock

import app
import config
import prices
import scanner
from deal_desk import analyze

HISTORY = json.loads((Path(__file__).parent / "fixtures/history_combo.json").read_text(encoding="utf-8"))
COMBO = next(s for s in config.SEARCHES if s["name"] == "Combo")
VALUES = {("cpu", "Ryzen 7 5800X3D"): 300, ("mobo", "ASUS X570-E GAMING"): 200,
          ("ram", "DDR4 Desktop 64GB (2x32GB) 3600"): 100, ("gpu", "RTX 3090 Ti"): 1500}


class InclusionContractTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(prices.PRICES, {key: {"value": value, "sales": 10,
            "confidence": "high", "kind": "exact"} for key, value in VALUES.items()}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_screenshot_history_is_not_inventory_or_damage(self):
        result = scanner.score_listing(HISTORY, COMBO)
        self.assertEqual({p["part"] for p in result["parts"]}, {"cpu", "mobo", "ram"})
        self.assertEqual(result["parts_value"], 600)
        self.assertEqual(result["profit"], -482.57)
        self.assertFalse(result["is_deal"])
        self.assertFalse(any("Description mentions" in f for f in result["flags"]))

    def test_desk_ignores_history_in_model_conflicts_and_references(self):
        # Isolate history from the real listing's independently conflicting MPN field.
        result = analyze({**HISTORY, "specifics": []}, "pc")
        cpu = next(p for p in result["parts"] if p["part"] == "cpu")
        gpu = next(p for p in result["parts"] if p["part"] == "gpu")
        self.assertEqual(cpu["model"], "Ryzen 7 5800X3D")
        self.assertIsNone(gpu["model"])
        self.assertIsNone(gpu["reference"])
        self.assertEqual(gpu["evidence"], [])
        self.assertIn("gpu", result["unknowns"])

    def test_real_listing_conflicting_mpn_is_still_reported(self):
        result = analyze(HISTORY, "pc")
        cpu = next(p for p in result["parts"] if p["part"] == "cpu")
        self.assertEqual(cpu["status"], "Conflicting models")
        self.assertIsNone(cpu["reference"])

    def test_history_negatives_and_recommendations_never_add_optional_gpu(self):
        for text in ["My PC ran an RTX 3090 Ti in that slot.", "Tested with an RTX 3090 Ti.",
                     "Previously paired with RTX 3090 Ti.", "I upgraded to an RTX 3090 Ti.",
                     "Recommended GPU: RTX 3090 Ti", "Compatible with RTX 3090 Ti.",
                     "RTX 3090 Ti shown in photos is not included.", "GPU not included: RTX 3090 Ti",
                     "Last photo shows an RTX 3090 Ti in my old PC.", "RTX 3090 Ti"]:
            with self.subTest(text=text):
                listing = {**HISTORY, "description": [text], "specifics": []}
                self.assertNotIn("gpu", [p["part"] for p in scanner.score_listing(listing, COMBO)["parts"]])

    def test_explicit_included_gpu_survives_the_filter(self):
        for text in ["GPU: RTX 3090 Ti", "Graphics card: EVGA RTX 3090 Ti FTW3",
                     "Also includes an RTX 3090 Ti.", "Comes with RTX 3090 Ti."]:
            with self.subTest(text=text):
                result = scanner.score_listing({**HISTORY, "description": [text], "specifics": []}, COMBO)
                self.assertEqual(next(p for p in result["parts"] if p["part"] == "gpu")["model"], "RTX 3090 Ti")

    def test_description_exclusion_overrides_title_in_scanner_and_desk(self):
        for text in ["GPU not included.", "GPU: not included.", "RTX 3090 Ti is not included.", "No RTX 3090 Ti."]:
            with self.subTest(text=text):
                listing = {**HISTORY, "title": HISTORY["title"] + " RTX 3090 Ti", "description": [text]}
                self.assertNotIn("gpu", [p["part"] for p in scanner.score_listing(listing, COMBO)["parts"]])
                self.assertIsNone(next(p for p in analyze(listing, "pc")["parts"] if p["part"] == "gpu")["reference"])

    def test_gpu_choices_and_material_suffixes_are_conflicts(self):
        for text in ["RTX 3090 Ti or RTX 3070", "RTX 3070 or RTX 3070 Ti"]:
            with self.subTest(text=text):
                model, problem = scanner.find_part("gpu", text)
                self.assertIsNone(model)
                self.assertIn("several", problem)

    def test_claimed_no_damage_and_actual_damage_are_distinct(self):
        for text, damaged in [("No bent pins, no broken ports.", False), ("No damage.", False),
                              ("No bent pins on the CPU, no broken or damaged ports.", False),
                              ("One bent pin on the CPU.", True), ("Untested, sold as-is.", True),
                              ("No bent pins, but damaged ports.", True)]:
            with self.subTest(text=text):
                result = scanner.score_listing({**HISTORY, "description": [text]}, COMBO)
                self.assertEqual(any("Description mentions" in f for f in result["flags"]), damaged)

    def test_same_listing_through_evaluate_and_desk_http_entry_points(self):
        client = app.app.test_client()
        body = {**HISTORY, "description": "\n".join(HISTORY["description"])}
        evaluated = client.post("/api/evaluate", json=body)
        desk = client.post("/api/desk/analyze", json={**body, "kind": "pc"})
        self.assertEqual(evaluated.status_code, 200)
        self.assertEqual(desk.status_code, 200)
        for response in (evaluated, desk):
            listing = response.get_json()["listing"]
            self.assertEqual(listing["parts_value"], 600)
            self.assertFalse(listing["is_deal"])


class LiveScanFalsePositiveTest(unittest.TestCase):
    """Text minimized from listings in the December 7, 2026 scan that were priced for RAM they don't include."""

    def parts(self, title, description=(), specifics=()):
        listing = {"title": title, "price": 100, "shipping": 0,
                   "description": list(description), "specifics": list(specifics)}
        return {p["part"] for p in scanner.score_listing(listing, COMBO)["parts"]}

    def assert_no_ram(self, title, description=(), specifics=()):
        self.assertNotIn("ram", self.parts(title, description, specifics))
        listing = {"title": title, "price": 100, "shipping": 0,
                   "description": list(description), "specifics": list(specifics)}
        ram = next(p for p in analyze(listing, "pc")["parts"] if p["part"] == "ram")
        self.assertIsNone(ram["reference"])

    def test_exclusion_list_under_a_heading(self):
        self.assert_no_ram("MACHINIST X99-PR9 Motherboard Xeon E5-2680 v4",
                           ["DOES NOT INCLUDE:", "RAM", "storage/boot drive",
                            "Support for:", "(4x) DDR4 RAM",
                            "modules (all four slots tested. if you want 128GB of RAM you'll need ECC)"],
                           ["Memory Type: DDR4 SDRAM"])

    def test_inline_not_included_list_and_optane_module(self):
        self.assert_no_ram("Alienware Aurora R6 Motherboard Z270 DDR4 + i7-7700",
                           ["Intel Optane Memory 16GB (M.2 2280), installed in the M.2 slot",
                            "Also not included: RAM, CPU cooler, Wi-Fi card, graphics card, drives."],
                           ["Memory Type: DDR4 SDRAM"])
        self.assert_no_ram("Z270 Motherboard + i7-7700 combo", ["Intel Optane Memory 16GB installed"],
                           ["Memory Type: DDR4 SDRAM"])

    def test_not_included_list_keeps_the_cpu_when_only_its_cooler_is_listed(self):
        found = self.parts("Z270 Motherboard + i7-7700 combo",
                           ["NOT included: I/O shield, CPU cooler mounting backplate, screws."])
        self.assertEqual(found, {"cpu", "mobo"})

    def test_missing_accessories_do_not_remove_the_part_they_belong_to(self):
        for description in [["Not included:", "- Motherboard box, manual, SATA cables and screws"],
                            ["Does not include: motherboard box, CPU cooler, RAM slot covers."],
                            ["Not included:", "- screws", "Specs", "CPU: i7-7700", "Memory: 16GB DDR4"]]:
            with self.subTest(description=description):
                found = self.parts("Z270 Motherboard + i7-7700 + 16GB DDR4 combo", description)
                self.assertEqual(found, {"cpu", "mobo", "ram"})

    def test_capability_and_bandwidth_statements(self):
        for line in ["128GB DDR4-3200 Memory Supported", "128GB Dual Channel 4 x 288pin DIMM Support",
                     "This board can handle a total of 128GB memory",
                     "Features dual 32Gb/s M.2 slots and DDR4 memory support",
                     "if you want 128GB of RAM you'll need ECC"]:
            with self.subTest(line=line):
                self.assert_no_ram("Gigabyte B550M DS3H + Ryzen 5 5600X combo", [line],
                                   ["Memory Type: DDR4 SDRAM"])

    def test_ram_seen_in_a_photo_of_the_sellers_system(self):
        self.assert_no_ram("ASUS Maximus VIII Hero Z170 + i7-6700K combo",
                           ["See the system info screenshot in the photos showing the i7-6700K running on "
                            "this board with 64GB RAM. Includes: board, CPU and cooler."])

    def test_sellers_other_listings_are_not_this_listing(self):
        description = ["MSI Z370 SLI Plus with i5-8400.", "You might also like",
                       "CyberPower PC Desktop Ryzen 3 2300X 16GB RAM 256GB SSD RX 570 4GB",
                       "Apple iPhone 16 Pro 128GB - Cracked, damaged back"]
        self.assert_no_ram("MSI Z370 SLI Plus + Intel Core i5-8400 bundle", description)
        result = scanner.score_listing({"title": "MSI Z370 SLI Plus + Intel Core i5-8400 bundle",
                                        "price": 100, "shipping": 0, "description": description}, COMBO)
        self.assertFalse(any("Description mentions" in flag for flag in result["flags"]))

    def test_soldered_memory_has_no_separate_value(self):
        self.assert_no_ram("Dell Latitude 7350 Laptop Motherboard Core Ultra 5 135U + 32GB DDR5",
                           specifics=["Memory Type: LPDDR5", "Number of Memory Slots: 0", "Features: 32GB RAM!"])
        self.assert_no_ram("Jetson combo board", ["8GB LPDDR4X system memory"])
        self.assert_no_ram("Mini-ITX motherboard CPU combo", ["Integrated Intel Graphics - 4GB DDR4 On-Board"])

    def test_quadro_memory_is_not_system_ram(self):
        self.assert_no_ram("Dell Precision 5530 Motherboard i5-8400H Quadro P1000 4GB Tested",
                           specifics=["Memory Type: DDR4 SDRAM"])

    def test_included_ram_still_counts(self):
        for line in ["RAM: 16GB G.Skill Ripjaws V DDR4 3200 (2x8GB)",
                     "Includes 16GB (2x8GB) DDR4-3200, supports XMP.",
                     "8GB GPU onboard memory. RAM: 16GB DDR4",
                     "RAM: 16GB DDR4 3200 (2x8GB), XMP supported",
                     "RAM: 16GB DDR4 (2x8GB), message me if you have questions"]:
            with self.subTest(line=line):
                self.assertIn("ram", self.parts("Gigabyte B550M DS3H + Ryzen 5 5600X combo", [line]))

    def test_broken_hardware_is_never_valued_at_working_prices(self):
        value = {"value": 195, "sales": 10, "confidence": "high", "kind": "exact"}
        gpu_search = next(s for s in config.SEARCHES if s["name"] == "GPU")
        with mock.patch.dict(prices.PRICES, {("gpu", "RTX 2070"): value}):
            for title, condition in [("EVGA RTX 2070 - NOT WORKING *PARTS ONLY*", "Used"),
                                     ("EVGA RTX 2070 for parts or repair", "Used"),
                                     ("EVGA RTX 2070", "For parts or not working")]:
                with self.subTest(title=title, condition=condition):
                    result = scanner.score_listing({"title": title, "price": 75, "shipping": 0,
                                                    "condition": condition}, gpu_search)
                    self.assertEqual([p["model"] for p in result["parts"]], ["RTX 2070"])
                    self.assertEqual(result["parts_value"], 0)
                    self.assertFalse(result["is_deal"])
            working = scanner.score_listing({"title": "EVGA RTX 2070, tested, no POST issues",
                                             "price": 75, "shipping": 0}, gpu_search)
            self.assertEqual(working["parts_value"], 195)


if __name__ == "__main__":
    unittest.main()
