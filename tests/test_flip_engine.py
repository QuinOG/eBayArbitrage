import os
import tempfile
import unittest

import alerts
import inventory
import scanner
import triage


class TestTriageAlertsFlipEngine(unittest.TestCase):
    def test_dismiss_hides_until_price_drops_and_restore_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "triage.json")
            state = triage.dismiss_listing("123", price=200.0, title="RTX 3060", path=path)
            self.assertTrue(triage.is_hidden("123", 200.0, state))
            self.assertTrue(triage.is_hidden("123", 210.0, state))
            # Seller drops price -> resurfaces automatically
            self.assertFalse(triage.is_hidden("123", 185.0, state))

            state = triage.restore_listing("123", path=path)
            self.assertFalse(triage.is_hidden("123", 200.0, state))

            state = triage.mark_bought("123", price=180.0, title="RTX 3060", inventory_ids=["inv-1"], path=path)
            self.assertTrue(triage.is_hidden("123", 100.0, state))

    def test_classify_flip_ready_filters_dead_and_damaged_platforms(self):
        ok, _ = scanner.classify_flip_ready({"title": "Ryzen 5 5600 + MSI B550M PRO"}, [{"model": "Ryzen 5 5600"}], [])
        self.assertTrue(ok)

        bad_old, _ = scanner.classify_flip_ready({"title": "ASUS H110M-C + Intel Core i5-6500"}, [{"model": "Core i5-6500"}], [])
        self.assertFalse(bad_old)

        bad_dmg, _ = scanner.classify_flip_ready({"title": "Ryzen 5 5600 + B550"}, [], ["Description mentions 'damaged'."])
        self.assertFalse(bad_dmg)

    def test_alert_candidate_filtering_and_deduplication(self):
        deals = [
            {"item_id": "1", "title": "Ryzen 5 5600 + B550", "price": 120.0, "profit": 45.0, "flip_ready": True},
            {"item_id": "2", "title": "i5-6500 + H110", "price": 50.0, "profit": 40.0, "flip_ready": False},
            {"item_id": "3", "title": "Ryzen 7 5700X", "price": 150.0, "profit": 10.0, "flip_ready": True},
        ]
        cands = alerts.filter_alert_candidates(deals, min_profit=25.0, flip_only=True, sent_map={}, triage_state={"dismissed": {}, "bought": {}})
        self.assertEqual([c["item_id"] for c in cands], ["1"])

        # Already alerted at $120 -> skipped; price drop to $105 -> alerted again
        sent = {"1": {"price": 120.0}}
        self.assertEqual(alerts.filter_alert_candidates(deals, min_profit=25.0, sent_map=sent, triage_state={"dismissed": {}, "bought": {}}), [])
        deals[0]["price"] = 105.0
        cands2 = alerts.filter_alert_candidates(deals, min_profit=25.0, sent_map=sent, triage_state={"dismissed": {}, "bought": {}})
        self.assertEqual([c["item_id"] for c in cands2], ["1"])

    def test_gmail_email_message_formatting(self):
        deal = {
            "search": "Combo",
            "title": "Ryzen 5 5600 + B550M",
            "listing_url": "https://www.ebay.com/itm/123456789",
            "condition": "Used",
            "price": 130.0,
            "shipping": 0.0,
            "tax": 9.75,
            "parts_value": 190.0,
            "profit": 50.25,
            "parts": [{"model": "Ryzen 5 5600", "value": 95.0, "confidence": "high", "kind": "active_bin"}],
        }
        msg = alerts.build_email_message([deal], {"Ryzen 5 5600 + B550M": ["Pairs with DDR4 RAM"]}, "me@gmail.com", "me@gmail.com")
        self.assertIn("+$50.25", msg["Subject"])
        self.assertEqual(msg["To"], "me@gmail.com")
        body = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Pairs with DDR4 RAM", body)
        self.assertIn("https://www.ebay.com/itm/123456789", body)

    def test_mobo_build_cap_prevents_vintage_board_inflation(self):
        # X99-E ($204) paired with i7-6800K ($23.57) -> board capped at $50.00 floor (2.0x = $47.14 -> floor $50)
        parts = [
            {"part": "cpu", "model": "Core i7-6800K", "value": 23.57},
            {"part": "mobo", "model": "ASUS X99-E", "value": 204.00},
        ]
        flags = []
        capped = scanner.apply_mobo_build_cap(parts, flags, force=True)
        self.assertTrue(capped)
        self.assertEqual(parts[1]["value"], 50.0)
        self.assertEqual(parts[1]["raw_value"], 204.0)
        self.assertTrue(any("capped at $50.00" in f for f in flags))

        # $50 CPU + $130 board -> capped at $100.00 (2.0x CPU)
        mid = [
            {"part": "cpu", "model": "Core i5-10400", "value": 50.0},
            {"part": "mobo", "model": "ASUS B460", "value": 130.0},
        ]
        flags_mid = []
        self.assertTrue(scanner.apply_mobo_build_cap(mid, flags_mid, force=True))
        self.assertEqual(mid[1]["value"], 100.0)

        # Modern Ryzen 5 5600 ($90) + B550M ($85) -> untouched ($85 <= $110 max)
        modern = [
            {"part": "cpu", "model": "Ryzen 5 5600", "value": 90.0},
            {"part": "mobo", "model": "MSI B550M", "value": 85.0},
        ]
        flags2 = []
        self.assertFalse(scanner.apply_mobo_build_cap(modern, flags2, force=True))
        self.assertEqual(modern[1]["value"], 85.0)

    def test_build_and_flip_ledger_profit_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "builds.json")
            b1 = inventory.add_build({
                "name": "Ryzen 5 5600 + RTX 3060 32GB",
                "status": "sold",
                "parts_summary": "5600, B550, 2x16GB DDR4, RTX 3060",
                "parts_cost": 350.0,
                "extra_cost": 120.0,
                "sale_price": 680.0,
            }, path=path)
            self.assertEqual(b1["total_cost"], 470.0)
            self.assertEqual(b1["net_profit"], 210.0)

            b2 = inventory.add_build({
                "name": "i5-12400F + RTX 4060",
                "status": "building",
                "parts_cost": 400.0,
                "extra_cost": 110.0,
            }, path=path)
            self.assertIsNone(b2["net_profit"])

            summary = inventory.summarize_builds(inventory.load_builds(path))
            self.assertEqual(summary["total_builds"], 2)
            self.assertEqual(summary["sold_count"], 1)
            self.assertEqual(summary["realized_profit"], 210.0)
            self.assertEqual(summary["avg_profit"], 210.0)


if __name__ == "__main__":
    unittest.main()
