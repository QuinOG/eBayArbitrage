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
        def dd(delivered, market=20000, eligible=True):
            return {"eligible": eligible, "delivered_cents": delivered, "market_cents": market,
                    "discount_pct": round(100 * (market - delivered) / market, 2), "sample_count": 9,
                    "expires_at": "2999-01-01T00:00:00Z", "condition_evidence": ["Seller: tested and working"]}
        tri = {"dismissed": {}, "bought": {}}
        deals = [
            {"item_id": "1", "title": "RTX 3060 Ti", "price": 150.0, "deal_decision": dd(16000)},
            # Large spread but the scanner rejected it: no alert.
            {"item_id": "2", "title": "i5-6500 + H110", "price": 50.0, "profit": 90.0, "deal_decision": dd(5000, eligible=False)},
            # Legacy listing with only a profit figure: no alert.
            {"item_id": "3", "title": "Ryzen 7 5700X", "price": 150.0, "profit": 60.0, "flip_ready": True},
        ]
        cands = alerts.filter_alert_candidates(deals, triage_state=tri)
        self.assertEqual([c["item_id"] for c in cands], ["1"])

        # Already delivered at $160 -> skipped; delivered cost drops to $150 -> alerted again
        sent = {"1": {"delivered_cents": 16000}}
        self.assertEqual(alerts.filter_alert_candidates(deals, sent_map=sent, triage_state=tri), [])
        deals[0]["deal_decision"] = dd(15000)
        cands2 = alerts.filter_alert_candidates(deals, sent_map=sent, triage_state=tri)
        self.assertEqual([c["item_id"] for c in cands2], ["1"])

    def test_gmail_email_message_formatting(self):
        deal = {
            "search": "GPU",
            "item_id": "123456789",
            "title": "EVGA RTX 3060 Ti 8GB",
            "listing_url": "https://www.ebay.com/itm/123456789",
            "condition": "Used",
            "price": 150.0,
            "shipping": 10.0,
            "deal_decision": {"eligible": True, "variant": "RTX 3060 Ti", "delivered_cents": 16000,
                              "market_cents": 20000, "discount_pct": 20.0, "sample_count": 9,
                              "expires_at": "2999-01-01T00:00:00Z",
                              "condition_evidence": ["Seller: tested and working"]},
        }
        msg = alerts.build_email_message([deal], {"EVGA RTX 3060 Ti 8GB": ["Pairs with DDR4 RAM"]}, "me@gmail.com", "me@gmail.com")
        self.assertIn("RTX 3060 Ti, $160.00 delivered, 20% below $200.00.", msg["Subject"])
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
