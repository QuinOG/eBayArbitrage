import unittest
from unittest import mock

import alerts
import app
import config
import prices
import scanner
from tests.test_scoring import FIXTURE


class MinSpecFilterTests(unittest.TestCase):
    def test_intel_cpu_minimums(self):
        # Passing: i7-8700 / i5-10400 / i3-12100 and newer
        for model in (
            "Core i7-8700", "Core i7-8700K", "Core i7-8086K",
            "Core i7-9700K", "Core i9-9900K",
            "Core i5-10400", "Core i5-10400F", "Core i5-10600K", "Core i7-10700K",
            "Core i5-11400F", "Core i7-11700K",
            "Core i3-12100", "Core i3-12100F", "Core i5-12400F", "Core i7-12700K",
            "Core i3-13100", "Core i5-13600K", "Core i9-14900K",
            "Core Ultra 5 245K", "Core Ultra 7 265K",
        ):
            ok, reason = scanner.cpu_meets_min_spec(model)
            self.assertTrue(ok, f"Expected {model} to pass, got: {reason}")

        # Failing: older or lower-tier than i7-8700 / i5-10400 / i3-12100
        for model in (
            "Core i7-7700K", "Core i7-6700K", "Core i7-4790K", "Core i5-7500",
            "Core i5-8400", "Core i5-8600K", "Core i5-9400F", "Core i5-9600K",
            "Core i3-8100", "Core i3-9100F", "Core i3-10100", "Core i3-10100F",
            "Core i3-11100",
            "Core i7-8750H", "Core i5-10300H", "Core i5-8265U",
            "Xeon E5-2690 v4", "Pentium G4560", "Celeron G3900", "Core 2 Q6600",
        ):
            ok, reason = scanner.cpu_meets_min_spec(model)
            self.assertFalse(ok, f"Expected {model} to fail")
            self.assertTrue(reason)

    def test_amd_cpu_minimums(self):
        # Passing: Ryzen 5 2600 / Ryzen 7 2700 and newer Ryzen 5/7/9
        for model in (
            "Ryzen 5 2600", "Ryzen 5 2600X", "Ryzen 7 2700", "Ryzen 7 2700X",
            "Ryzen 5 3600", "Ryzen 7 3700X", "Ryzen 9 3900X",
            "Ryzen 5 5500", "Ryzen 5 5600", "Ryzen 5 5600X",
            "Ryzen 7 5700X3D", "Ryzen 7 5800X3D", "Ryzen 9 5950X",
            "Ryzen 5 7500F", "Ryzen 5 7600", "Ryzen 7 7800X3D", "Ryzen 7 9800X3D",
        ):
            ok, reason = scanner.cpu_meets_min_spec(model)
            self.assertTrue(ok, f"Expected {model} to pass, got: {reason}")

        # Failing: 1000-series, Ryzen 5 2400G/2500X, Ryzen 3, server/legacy
        for model in (
            "Ryzen 5 1600", "Ryzen 7 1700", "Ryzen 7 1800X",
            "Ryzen 5 2400G", "Ryzen 5 2500X",
            "Ryzen 3 1200", "Ryzen 3 2200G", "Ryzen 3 3100", "Ryzen 3 3200G", "Ryzen 3 4100",
            "Ryzen 5 5600H",
            "Threadripper 3970X", "EPYC 7742", "FX-8350",
        ):
            ok, reason = scanner.cpu_meets_min_spec(model)
            self.assertFalse(ok, f"Expected {model} to fail")
            self.assertTrue(reason)

    def test_nvidia_gpu_minimums(self):
        # Passing: GTX 1070 / GTX 1660 and newer gaming GPUs
        for model in (
            "GTX 1070", "GTX 1070 Ti", "GTX 1080", "GTX 1080 Ti",
            "GTX 1660", "GTX 1660 SUPER", "GTX 1660 Ti",
            "RTX 2060 6GB", "RTX 2060 SUPER", "RTX 2070", "RTX 2080 Ti",
            "RTX 3050 8GB", "RTX 3060 12GB", "RTX 3060 Ti", "RTX 3070", "RTX 3080",
            "RTX 4060", "RTX 4070 SUPER", "RTX 4090",
            "RTX 5060", "RTX 5070 Ti", "RTX 5090",
        ):
            ok, reason = scanner.gpu_meets_min_spec(model)
            self.assertTrue(ok, f"Expected {model} to pass, got: {reason}")

        # Failing: below GTX 1070 / GTX 1660 or workstation/GT cards
        for model in (
            "GTX 1060 6GB", "GTX 1060 3GB", "GTX 1050 Ti", "GTX 1050 2GB",
            "GTX 1650", "GTX 1650 SUPER",
            "GTX 980 Ti", "GTX 970", "GTX 960", "GTX 750 Ti",
            "GT 1030 2GB", "GT 710",
            "Quadro P2000", "RTX A4000", "Tesla P40", "T1000",
        ):
            ok, reason = scanner.gpu_meets_min_spec(model)
            self.assertFalse(ok, f"Expected {model} to fail")
            self.assertTrue(reason)

    def test_amd_and_intel_gpu_minimums(self):
        # Passing: RX 5600 XT / RX Vega 56 and newer
        for model in (
            "RX 5600 XT", "RX 5700", "RX 5700 XT",
            "RX Vega 56", "RX Vega 64", "Radeon VII",
            "RX 6600", "RX 6600 XT", "RX 6650 XT", "RX 6700 XT", "RX 6800 XT", "RX 6950 XT",
            "RX 7600", "RX 7700 XT", "RX 7800 XT", "RX 7900 XTX",
            "RX 9070", "RX 9070 XT",
            "Arc A580", "Arc A750", "Arc A770 16GB", "Arc B570", "Arc B580",
        ):
            ok, reason = scanner.gpu_meets_min_spec(model)
            self.assertTrue(ok, f"Expected {model} to pass, got: {reason}")

        # Failing: older Polaris / R-series / RX 5500 XT / RX 6500 XT / low-end Arc
        for model in (
            "RX 5600", "RX 5500 XT 8GB", "RX 6500 XT 4GB", "RX 6400",
            "RX 590", "RX 580 8GB", "RX 570 4GB", "RX 560", "RX 550",
            "RX 480 8GB", "RX 470 4GB",
            "R9 390", "R7 260X", "HD 7970",
            "Arc A380", "Arc A310",
        ):
            ok, reason = scanner.gpu_meets_min_spec(model)
            self.assertFalse(ok, f"Expected {model} to fail")
            self.assertTrue(reason)

    def test_mobo_and_ram_minimums(self):
        for model in ("ASUS B550-PLUS", "MSI B450 TOMAHAWK", "ASUS Z390-A", "Gigabyte B660M", "MSI B650"):
            self.assertTrue(scanner.mobo_meets_min_spec(model)[0], model)
        for model in ("ASUS Z170-A", "MSI B250M", "Gigabyte Z97X", "ASUS X99-A"):
            self.assertFalse(scanner.mobo_meets_min_spec(model)[0], model)
        self.assertTrue(scanner.ram_meets_min_spec("DDR4 Desktop 16GB (2x8GB) 3200")[0])
        self.assertTrue(scanner.ram_meets_min_spec("DDR5 Desktop 32GB (2x16GB) 6000")[0])
        self.assertFalse(scanner.ram_meets_min_spec("DDR3 Desktop 16GB (2x8GB) 1600")[0])

    def test_score_listing_sets_meets_min_spec(self):
        with mock.patch.dict(prices.PRICES, FIXTURE, clear=True):
            search = {"name": "CPU", "parts": ["cpu"], "required": ["cpu"]}
            good = scanner.score_listing({"title": "Intel Core i7-8700", "price": 40.0, "shipping": 0.0}, search)
            self.assertTrue(good["meets_min_spec"])
            self.assertEqual(good["min_spec_note"], "")

            old = scanner.score_listing({"title": "Intel Core i5-9400F", "price": 40.0, "shipping": 0.0}, search)
            self.assertFalse(old["meets_min_spec"])
            self.assertIn("i5-9400F", old["min_spec_note"])

    def test_alerts_follow_deal_decision_not_profit(self):
        # Min spec and profit are scanner inputs. Alerts follow only the scanner's deal_decision.
        decision = {"eligible": True, "delivered_cents": 5000, "market_cents": 8000, "discount_pct": 37.5,
                    "sample_count": 8, "expires_at": "2999-01-01T00:00:00Z",
                    "condition_evidence": ["Seller: tested working"]}
        listings = [
            {"item_id": "1", "title": "GTX 1060 6GB", "price": 20.0, "profit": 50.0,
             "confidence": "high", "flip_ready": True, "meets_min_spec": False,
             "deal_decision": {"eligible": False, "reasons": ["below minimum spec"]}},
            {"item_id": "2", "title": "GTX 1070", "price": 50.0, "profit": 50.0,
             "confidence": "high", "flip_ready": True, "meets_min_spec": True, "deal_decision": decision},
            {"item_id": "3", "title": "GTX 1080", "price": 60.0, "profit": 90.0,
             "confidence": "high", "flip_ready": True, "meets_min_spec": True},
        ]
        cands = alerts.filter_alert_candidates(listings, sent_map={}, triage_state={})
        self.assertEqual([c["item_id"] for c in cands], ["2"])

    def test_api_deals_uses_discount_rule_not_profit_targets(self):
        with mock.patch.dict(app.SCAN_CACHE, at=0.0, result=None, clear=True), \
                mock.patch("app.scan_all", return_value=([], [])):
            client = app.app.test_client()
            res = client.get("/api/deals").get_json()
            self.assertEqual(res["min_discount_pct"], config.DEAL_MIN_DISCOUNT_PCT)
            for old in ("min_profit", "min_local_flip_profit", "max_high_conf_loss"):
                self.assertNotIn(old, res)


if __name__ == "__main__":
    unittest.main()
