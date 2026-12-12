import os
"""The deal feed shows only unexpired, eligible fixed-price decisions, and every surface agrees."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import app
import config

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def listing(item_id, eligible=True, expires=NOW + timedelta(minutes=20), market=20000, delivered=16000,
            reasons=None, **extra):
    decision = {
        "eligible": eligible,
        "expires_at": iso(expires) if isinstance(expires, datetime) else expires,
        "reasons": reasons if reasons is not None else ([] if eligible else ["discount_below_minimum"]),
        "market_cents": market,
        "delivered_cents": delivered,
        "discount_pct": None if not market else (market - delivered) * 100 / market,
        "sample_count": 9,
        "condition_evidence": {"status": "seller_claims_working", "working": [{"source": "description", "text": "Works great"}]},
    }
    return {"item_id": item_id, "title": f"Item {item_id}", "search": "GPU", "price": delivered / 100,
            "deal_decision": decision, **extra}


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch("app.current_decision_version", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def kind(self, row):
        return app.classify_listing(row, NOW)

    def test_eligible_and_unexpired_is_shown(self):
        self.assertEqual(self.kind(listing("1")), "eligible")

    def test_expired_eligible_is_hidden(self):
        self.assertEqual(self.kind(listing("1", expires=NOW - timedelta(seconds=1))), "expired")
        self.assertEqual(self.kind(listing("1", expires=NOW)), "expired")

    def test_missing_or_malformed_expiry_is_hidden(self):
        self.assertEqual(self.kind(listing("1", expires=None)), "expired")
        self.assertEqual(self.kind(listing("1", expires="tomorrow")), "expired")

    def test_naive_and_offset_expiry_are_read_as_utc(self):
        naive = (NOW + timedelta(minutes=5)).replace(tzinfo=None).isoformat()
        self.assertEqual(self.kind(listing("1", expires=naive)), "eligible")
        offset = (NOW - timedelta(minutes=5)).astimezone(timezone(timedelta(hours=-5))).isoformat()
        self.assertEqual(self.kind(listing("1", expires=offset)), "expired")

    def test_ineligible_is_hidden_even_with_good_numbers(self):
        self.assertEqual(self.kind(listing("1", eligible=False)), "ineligible")

    def test_truthy_non_bool_eligible_is_not_trusted(self):
        row = listing("1")
        row["deal_decision"]["eligible"] = "yes"
        self.assertEqual(self.kind(row), "undecided")

    def test_cached_row_without_decision_is_undecided(self):
        self.assertEqual(self.kind({"title": "Old cached row", "profit": 300}), "undecided")
        self.assertEqual(self.kind({"title": "Bad", "deal_decision": "eligible"}), "undecided")

    def test_auctions_never_enter_the_feed(self):
        self.assertEqual(self.kind(listing("1", buying_option="AUCTION")), "auction")
        self.assertEqual(self.kind(listing("1", lane="auction")), "auction")

    def test_integer_cents_boundary_at_ten_percent(self):
        with mock.patch.object(config, "DEAL_MIN_DISCOUNT_PCT", 10):
            self.assertEqual(self.kind(listing("1", market=20000, delivered=18000)), "eligible")
            self.assertEqual(self.kind(listing("1", market=20000, delivered=18001)), "ineligible")
            self.assertEqual(self.kind(listing("1", market=4000, delivered=3600)), "eligible")

    def test_stale_decision_from_a_looser_rule_is_rechecked(self):
        # Decided eligible at 10%, but the preference is now 15%.
        with mock.patch.object(config, "DEAL_MIN_DISCOUNT_PCT", 15):
            self.assertEqual(self.kind(listing("1", market=20000, delivered=18000)), "ineligible")

    def test_missing_market_is_never_a_deal(self):
        self.assertEqual(self.kind(listing("1", market=None)), "ineligible")
        self.assertEqual(self.kind(listing("1", market=0, delivered=0)), "ineligible")

    def test_old_decision_version_is_undecided(self):
        with mock.patch("app.current_decision_version", return_value="deal-gate-2"):
            row = listing("1")
            row["deal_decision"]["version"] = "deal-gate-1"
            self.assertEqual(self.kind(row), "undecided")
            row["deal_decision"]["version"] = "deal-gate-2"
            self.assertEqual(self.kind(row), "eligible")


class FeedTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch("app.current_decision_version", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_counts_and_reasons_only_in_diagnostics(self):
        rows = [
            listing("ok"),
            listing("exp", expires=NOW - timedelta(minutes=1)),
            listing("rej", eligible=False, reasons=["fault_reported"]),
            listing("noprice", eligible=False, market=None, reasons=["no_market_data"]),
            {"title": "old"},
            listing("auc", buying_option="AUCTION"),
        ]
        deals, diag = app.deal_feed(rows, NOW)
        self.assertEqual([d["item_id"] for d in deals], ["ok"])
        self.assertEqual(diag, {
            "scanned": 6, "eligible": 1, "rejected": 2, "expired": 1, "undecided": 1, "auctions": 1,
            "no_price_data": 1, "by_reason": {"fault_reported": 1, "no_market_data": 1},
        })

    def test_rank_matched_first_then_discount(self):
        rows = [
            {**listing("small", market=20000, delivered=17000)},
            {**listing("big", market=20000, delivered=12000)},
            {**listing("shelf", market=20000, delivered=17500), "inventory_reasons": ["Fits AM4"]},
            {**listing("build", market=20000, delivered=17900), "inventory_reasons": ["Fits"], "completes_build": True},
        ]
        ranked = sorted(rows, key=app._rank_key)
        self.assertEqual([d["item_id"] for d in ranked], ["build", "shelf", "big", "small"])

    def status(self, rows, errors=(), coverage=()):
        _, diag = app.deal_feed(rows, NOW)
        return app.feed_status(diag, list(errors), list(coverage), True)["state"]

    def test_empty_states_are_distinct(self):
        self.assertEqual(self.status([listing("ok")]), "deals")
        self.assertEqual(self.status([listing("r", eligible=False)]), "no_qualifying_deals")
        self.assertEqual(self.status([listing("r", eligible=False, reasons=["comps_stale"])]), "no_price_data")
        self.assertEqual(self.status([{"title": "old"}]), "needs_rescan")
        self.assertEqual(self.status([listing("e", expires=NOW - timedelta(minutes=1))]), "expired")
        self.assertEqual(self.status([listing("r", eligible=False)], errors=["GPU failed"]), "scan_incomplete")
        self.assertEqual(self.status([], coverage=[{"name": "GPU", "complete": False}]), "scan_incomplete")
        _, diag = app.deal_feed([], NOW)
        self.assertEqual(app.feed_status(diag, [], [], False)["state"], "not_scanned")


class ApiTests(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.dict(app.SCAN_CACHE, at=0.0, result=None, clear=True),
                      mock.patch("app.current_decision_version", return_value=None),
                      mock.patch("app._annotate_inventory_matches", side_effect=lambda rows: rows)):
            patch.start()
            self.addCleanup(patch.stop)
        self.client = app.app.test_client()
        future = datetime.now(timezone.utc) + timedelta(minutes=20)
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.rows = [listing("ok", expires=future), listing("exp", expires=past),
                     listing("rej", eligible=False, expires=future), {"title": "legacy", "profit": 999}]

    def test_deals_returns_only_eligible(self):
        with mock.patch("app.scan_all", return_value=(self.rows, [])):
            body = self.client.get("/api/deals").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["ok"])
        self.assertEqual(body["diagnostics"]["rejected"], 1)
        self.assertEqual(body["diagnostics"]["expired"], 1)
        self.assertEqual(body["diagnostics"]["undecided"], 1)
        self.assertEqual(body["feed"]["state"], "deals")
        self.assertIn("monitoring", body)

    def test_cached_response_filters_stale_rows(self):
        app.SCAN_CACHE["result"] = (self.rows, [], [])
        app.SCAN_CACHE["at"] = 1.0
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertTrue(body["cached"])
        self.assertEqual([d["item_id"] for d in body["listings"]], ["ok"])

    def test_alert_check_sees_only_feed_deals(self):
        app.SCAN_CACHE["result"] = (self.rows, [], [])
        app.SCAN_CACHE["at"] = 1.0
        with mock.patch("app.alerts.check_and_send_alerts", return_value={"sent": 0}) as send:
            self.client.post("/api/alerts/check")
        self.assertEqual([d["item_id"] for d in send.call_args[0][0]], ["ok"])

    def test_inventory_recommendations_use_only_eligible(self):
        app.SCAN_CACHE["result"] = (self.rows, [], [])
        app.SCAN_CACHE["at"] = 1.0
        with mock.patch("app.inventory.load_inventory", return_value=[{"id": "x"}]), \
                mock.patch("app.inventory.suggest_builds", return_value=[]), \
                mock.patch("app.inventory.suggest_purchases", return_value=[]) as suggest:
            body = self.client.get("/api/inventory/recommendations").get_json()
        self.assertEqual([d["item_id"] for d in suggest.call_args[0][1]], ["ok"])
        self.assertEqual(body["eligible_deals"], 1)


class MonitoringTests(unittest.TestCase):
    def test_missing_health_reads_unknown(self):
        with mock.patch.object(app, "alerts", mock.Mock(spec=[])):
            self.assertEqual(app.monitoring_health()["status"], "unknown")

    def test_failing_health_reads_unknown(self):
        fake = mock.Mock()
        fake.worker_health.side_effect = RuntimeError("db locked")
        with mock.patch.object(app, "alerts", fake):
            self.assertEqual(app.monitoring_health()["status"], "unknown")

    def test_health_passes_through(self):
        fake = mock.Mock()
        fake.worker_health.return_value = {"status": "ok", "heartbeat_at": "2026-12-12T18:00:00Z"}
        with mock.patch.object(app, "alerts", fake):
            self.assertEqual(app.monitoring_health()["status"], "ok")
            body = app.app.test_client().get("/api/monitoring").get_json()
        self.assertEqual(body["monitoring"]["heartbeat_at"], "2026-12-12T18:00:00Z")


class ReservationRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def test_routes_report_unavailable_without_stock_module(self):
        with mock.patch("app._stock", return_value=None):
            self.assertEqual(self.client.post("/api/reservations", json={}).status_code, 501)
            self.assertEqual(self.client.post("/api/inventory/a/stage", json={"stage": "tested"}).status_code, 501)

    def test_reserve_validates_and_maps_errors(self):
        stock = mock.Mock()
        stock.reserve.side_effect = ValueError("Only 0 free")
        with mock.patch("app._stock", return_value=stock), \
                mock.patch("app.inventory_state", return_value={}), \
                mock.patch("app.inventory.load_inventory", return_value=[]):
            self.assertEqual(self.client.post("/api/reservations", json={"build_key": "", "allocations": []}).status_code, 400)
            res = self.client.post("/api/reservations", json={"build_key": "am4", "allocations": [{"id": "a", "qty": 1}]})
            self.assertEqual(res.status_code, 400)
            self.assertEqual(res.get_json()["error"], "Only 0 free")
            stock.reserve.side_effect = None
            stock.reserve.return_value = {"reservation_id": "r1", "build_key": "am4", "lines": []}
            res = self.client.post("/api/reservations", json={"build_key": "am4", "allocations": [{"id": "a", "qty": 1}]})
            self.assertEqual(res.status_code, 201)
            self.assertEqual(res.get_json()["reservation"]["reservation_id"], "r1")

    def test_stage_rejects_unknown_stage(self):
        with mock.patch("app._stock", return_value=mock.Mock()):
            self.assertEqual(self.client.post("/api/inventory/a/stage", json={"stage": "lost"}).status_code, 400)
            self.assertEqual(self.client.post("/api/inventory/a/stage", json={"stage": "tested", "qty": 0}).status_code, 400)

    def test_stage_validates_test_result_and_maps_missing_item(self):
        stock = mock.Mock()
        with mock.patch("app._stock", return_value=stock), \
                mock.patch("app.inventory_state", return_value={}), \
                mock.patch("app.inventory.load_inventory", return_value=[]):
            bad = self.client.post("/api/inventory/a/stage", json={"stage": "tested", "test_result": "passed"})
            self.assertEqual(bad.status_code, 400)
            stock.set_stage.assert_not_called()
            stock.set_stage.side_effect = ValueError("Inventory item 'zz' not found.")
            self.assertEqual(self.client.post("/api/inventory/zz/stage", json={"stage": "received"}).status_code, 404)
            stock.set_stage.side_effect = ValueError("Cannot move 'x' from tested to received.")
            self.assertEqual(self.client.post("/api/inventory/a/stage", json={"stage": "received"}).status_code, 400)
            stock.set_stage.side_effect = None
            stock.set_stage.return_value = {"item": {"id": "a"}, "released_reservations": [], "affected_builds": []}
            ok = self.client.post("/api/inventory/a/stage",
                                  json={"stage": "failed", "test_result": {"status": "fail", "notes": "artifacts", "evil": 1}})
            self.assertEqual(ok.status_code, 200)
            sent = stock.set_stage.call_args.kwargs["test_result"]
            self.assertEqual(sent["status"], "fail")
            self.assertEqual(sent["notes"], "artifacts")
            self.assertNotIn("evil", sent)


class StockIntegrationTests(unittest.TestCase):
    """The routes against the real stock module, on a scratch inventory file."""

    def setUp(self):
        import inventory
        import tempfile
        self.inventory = inventory
        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "inventory.json")
        self.patch = mock.patch.object(inventory, "INVENTORY_FILE", path)
        self.patch.start()
        self.item = inventory.add_item({"category": "gpu", "name": "RTX 3060 12GB", "quantity": 2, "unit_cost": 180})
        self.client = app.app.test_client()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_reserve_then_fail_releases_reservation(self):
        try:
            import stock  # noqa: F401
        except ImportError:
            self.skipTest("stock.py not installed")
        item_id = self.item["id"]
        res = self.client.post("/api/reservations", json={"build_key": "am4-3060", "allocations": [{"id": item_id, "qty": 1}]})
        self.assertEqual(res.status_code, 201, res.get_json())
        body = res.get_json()
        self.assertEqual(body["lifecycle"]["reserved"], 1)
        self.assertEqual(len(body["reservations"]), 1)
        # Two builds cannot claim more units than exist.
        over = self.client.post("/api/reservations", json={"build_key": "other", "allocations": [{"id": item_id, "qty": 2}]})
        self.assertEqual(over.status_code, 400)
        failed = self.client.post(f"/api/inventory/{item_id}/stage",
                                  json={"stage": "failed", "test_result": {"status": "fail"}})
        self.assertEqual(failed.status_code, 200, failed.get_json())
        self.assertEqual(len(failed.get_json()["released_reservations"]), 1)
        self.assertEqual(failed.get_json()["reservations"], [])
        released = self.client.delete("/api/reservations", json={"build_key": "am4-3060"})
        self.assertEqual(released.status_code, 200)


if __name__ == "__main__":
    unittest.main()
