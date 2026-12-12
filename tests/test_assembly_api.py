"""/assembly page and /api/assembly: cached-only by default, discount never below the configured minimum."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import app
import config


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def listing(item_id, market=20000, delivered=16000, eligible=True):
    expires = datetime.now(timezone.utc) + timedelta(minutes=30)
    return {"item_id": item_id, "title": f"Item {item_id}", "price": delivered / 100,
            "deal_decision": {"eligible": eligible, "expires_at": iso(expires), "reasons": [],
                              "market_cents": market, "delivered_cents": delivered}}


class AssemblyApiTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.plan = mock.Mock(return_value={"status": "ok"})
        patches = [
            mock.patch("app.current_decision_version", return_value=None),
            mock.patch.object(config, "DEAL_MIN_DISCOUNT_PCT", 10),
            mock.patch("app.get_cached_only"),
            mock.patch("app.cached_scan"),
            mock.patch("app.inventory.load_inventory", return_value=[{"id": "inv1"}]),
            mock.patch("shopping_plan.recommend_build", self.plan),
            mock.patch("app.pricing_health", return_value={"models": 0}),
            mock.patch("app.monitoring_health", return_value={"status": "unknown"}),
        ]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.cached_only, self.cached_scan = mocks[2], mocks[3]

    def set_cache(self, rows, at=1_700_000_000.0, errors=None, reports=None):
        self.cached_only.return_value = ((rows, errors or [], reports or []), at)

    def test_page_serves_static_assembly_html(self):
        resp = self.client.get("/assembly")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"<", resp.data)
        resp.close()

    def test_cache_miss_returns_honest_empty_status_without_scanning(self):
        self.cached_only.return_value = (None, 0.0)
        body = self.client.get("/api/assembly").get_json()
        self.cached_scan.assert_not_called()
        self.assertEqual(body["listings"], [])
        self.assertEqual(body["feed"]["state"], "not_scanned")
        self.assertIsNone(body["scanned_at"])
        self.assertEqual(body["errors"], [])
        self.assertEqual(body["coverage"], [])
        self.plan.assert_called_once_with([], [{"id": "inv1"}])
        for key in ("plan", "pricing", "monitoring"):
            self.assertIn(key, body)

    def test_cached_rows_feed_plan_and_inventory(self):
        self.set_cache([listing("a"), listing("b", eligible=False)])
        body = self.client.get("/api/assembly").get_json()
        self.cached_scan.assert_not_called()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["a"])
        self.assertEqual(body["plan"], {"status": "ok"})
        self.assertEqual(body["feed"]["state"], "deals")
        args = self.plan.call_args[0]
        self.assertEqual([d["item_id"] for d in args[0]], ["a"])
        self.assertEqual(args[1], [{"id": "inv1"}])

    def test_refresh_uses_cached_scan_refresh(self):
        self.cached_scan.return_value = (([listing("a")], [], []), 1_700_000_000.0)
        body = self.client.get("/api/assembly?refresh=1").get_json()
        self.cached_scan.assert_called_once_with(refresh=True)
        self.cached_only.assert_not_called()
        self.assertEqual(len(body["listings"]), 1)

    def test_refresh_zero_stays_cached_only(self):
        self.set_cache([])
        self.client.get("/api/assembly?refresh=0")
        self.cached_scan.assert_not_called()

    def test_discount_filters_with_integer_cents(self):
        # 20% exactly at the boundary passes; 19.99% fails.
        self.set_cache([listing("edge", 20000, 16000), listing("short", 20000, 16002)])
        body = self.client.get("/api/assembly?discount=20").get_json()
        self.assertEqual(body["discount_pct"], 20)
        self.assertEqual([d["item_id"] for d in body["listings"]], ["edge"])

    def test_discount_never_below_configured_minimum(self):
        # 5% off passes a 5% request but the configured minimum is 10%.
        self.set_cache([listing("small", 20000, 19000), listing("good", 20000, 18000)])
        for raw in ("5", "0", "-50", "abc", ""):
            body = self.client.get(f"/api/assembly?discount={raw}").get_json()
            self.assertEqual(body["discount_pct"], 10, raw)
            self.assertEqual([d["item_id"] for d in body["listings"]], ["good"], raw)

    def test_discount_capped_below_100(self):
        self.set_cache([listing("a")])
        body = self.client.get("/api/assembly?discount=500").get_json()
        self.assertEqual(body["discount_pct"], 99)
        self.assertEqual(body["listings"], [])

    def test_no_deals_at_higher_discount_is_not_reported_as_deals(self):
        self.set_cache([listing("a", 20000, 17000)])
        body = self.client.get("/api/assembly?discount=40").get_json()
        self.assertEqual(body["listings"], [])
        self.assertNotEqual(body["feed"]["state"], "deals")

    def test_incomplete_scan_is_reported(self):
        self.set_cache([], reports=[{"name": "GPU", "complete": False}])
        body = self.client.get("/api/assembly").get_json()
        self.assertEqual(body["feed"]["state"], "scan_incomplete")

    def test_plan_failure_is_reported_not_hidden(self):
        self.set_cache([listing("a")])
        self.plan.side_effect = RuntimeError("boom")
        resp = self.client.get("/api/assembly")
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(body["plan"])
        self.assertTrue(body["errors"])


if __name__ == "__main__":
    unittest.main()
