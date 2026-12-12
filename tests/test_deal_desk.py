import unittest
from unittest import mock

import app
from deal_desk import analyze, listing_url


class DeskTest(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def listing(self, title, description=()):
        return {"title": title, "description": list(description), "price": 200, "shipping": 0,
                "specifics": [], "condition": "Used", "listing_url": ""}

    def test_vague_pc_has_no_invented_models(self):
        result = analyze(self.listing("Gaming PC i7 + RTX"), "pc")
        self.assertEqual(set(result["unknowns"]), {"cpu", "gpu", "mobo", "ram"})
        self.assertTrue(all(p["model"] is None for p in result["parts"]))
        self.assertIn("CPU", result["questions"][0])
        self.assertTrue(any(item["id"] == "storage" for item in result["checklist"]))

    def test_gpu_has_no_missing_cpu_and_gets_variant_test(self):
        result = analyze(self.listing("MSI RTX 3060 12GB"), "gpu")
        self.assertEqual(result["unknowns"], [])
        self.assertEqual(result["parts"][0]["model"], "RTX 3060 12GB")
        self.assertEqual(len(result["parts"]), 1)
        self.assertTrue(any("8GB and 12GB" in item["text"] for item in result["checklist"]))
        self.assertEqual(result["parts"][0]["evidence"][0]["source"], "title")

    def test_gpu_unknown_vram_is_not_exact(self):
        result = analyze(self.listing("RTX 3060"), "gpu")
        self.assertIn("gpu", result["unknowns"])

    def test_system_memory_is_not_gpu_memory_evidence(self):
        result = analyze(self.listing("Gaming PC RTX 3060 8GB RAM"), "pc")
        gpu = next(p for p in result["parts"] if p["part"] == "gpu")
        self.assertIn("unknown", gpu["model"])
        self.assertIn("gpu", result["unknowns"])
        self.assertIsNone(gpu["reference"])

    def test_conflicting_gpu_models_on_one_line(self):
        result = analyze(self.listing("RTX 3060 12GB or RTX 3070"), "gpu")
        self.assertEqual(result["parts"][0]["status"], "Conflicting models")
        self.assertIsNone(result["parts"][0]["model"])

    def test_conflict_between_title_and_description(self):
        result = analyze(self.listing("RTX 3060 12GB", ["GPU: RTX 4060"]), "gpu")
        self.assertIsNone(result["parts"][0]["reference"])

    def test_excluded_gpu_not_counted(self):
        result = analyze(self.listing("Gaming PC RTX 3060 12GB", ["No GPU included"]), "pc")
        self.assertIn("gpu", result["unknowns"])
        result = analyze(self.listing("Gaming PC RTX 3060 12GB", ["GPU not included"]), "pc")
        self.assertIn("gpu", result["unknowns"])

    def test_missing_cpu_cooler_does_not_exclude_cpu(self):
        result = analyze(self.listing("Ryzen 5 3600 no CPU cooler"), "pc")
        cpu = next(p for p in result["parts"] if p["part"] == "cpu")
        self.assertEqual(cpu["model"], "Ryzen 5 3600")

    def test_complete_kit_can_resolve_material_pc_unknowns(self):
        result = analyze(self.listing("Ryzen 5 3600 + MSI B450 TOMAHAWK MAX + RTX 3060 12GB",
                         ["RAM: 16GB DDR4 2x8GB 3200"]), "pc")
        self.assertEqual(result["unknowns"], [])
        ram = next(p for p in result["parts"] if p["part"] == "ram")
        self.assertEqual(ram["status"], "Kit specification stated; SKU unverified")

    def test_urls_and_non_fetching_manual_intake(self):
        for url in ["javascript:alert(1)", "https://facebook.com.attacker.test/a", "https://ebay.com@evil.test/a", "http://facebook.com/a", "https://user:pw@ebay.com/a"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                listing_url(url)
        with mock.patch("app.get_item") as get_item:
            result = self.client.post("/api/desk/analyze", json={"kind": "gpu", "listing_url": "https://www.facebook.com/marketplace/item/123/",
                "title": "RTX 3060 12GB", "price": 180})
        self.assertEqual(result.status_code, 200)
        get_item.assert_not_called()

    def test_invalid_boundary_inputs(self):
        for body in [[], {"title": "x"}, {"title": "x", "price": -1}, {"title": "x", "price": "NaN"},
                     {"title": "x", "price": 1, "description": 4}, {"title": "x", "price": 1, "specifics": "no"},
                     {"title": "x", "price": 1, "kind": "other"}, {"title": "x", "price": 1, "specifics": [None]},
                     {"link": "https://facebook.com/marketplace/item/123"}]:
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/desk/analyze", json=body).status_code, 400)

    @mock.patch("app.get_item")
    def test_ebay_uses_existing_integration(self, get_item):
        get_item.return_value = self.listing("RTX 3060 12GB")
        get_item.return_value["shipping"] = None
        response = self.client.post("/api/desk/analyze", json={"kind": "gpu", "link": "123456789012"})
        self.assertEqual(response.status_code, 200)
        get_item.assert_called_once_with("123456789012")
        self.assertTrue(response.get_json()["shipping_unknown"])

    def test_pages_still_available(self):
        for url, text in [("/", "Deal desk"), ("/scanner/advanced", "Scanning eBay"), ("/evaluate", "Evaluate a listing")]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn(text, response.text)
