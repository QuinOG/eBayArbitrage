"""Shared scan feed: worker scans reach /api/deals and /api/assembly. No network, temp files only."""

from datetime import datetime, timezone
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

import alert_store
import app
from alert_store import AlertStore
from deal_worker import DealWorker

EMPTY_TRIAGE = {"dismissed": {}, "bought": {}}


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def row(item_id, now, eligible=True, ttl=1800, delivered=16000, market=20000, **extra):
    listing = {
        "item_id": item_id, "title": f"RTX 3060 Ti #{item_id}", "search": "GPU", "price": delivered / 100,
        "shipping": 0.0, "profit": 40.0, "listing_url": f"https://www.ebay.com/itm/{item_id}",
        "deal_decision": {
            "eligible": eligible, "expires_at": iso(now + ttl), "market_cents": market,
            "delivered_cents": delivered, "discount_pct": 100 * (market - delivered) / market,
            "sample_count": 9, "reasons": [] if eligible else ["discount_below_minimum"],
            "condition_evidence": [{"source": "description", "excerpt": "tested working"}],
        },
    }
    listing.update(extra)
    return listing


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class FeedBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "monitoring.db")
        self.now = time.time()
        self.clock = Clock(self.now)
        self.scans = []          # queue of (listings, errors) or Exception
        self.modes = []

    def scan(self, mode, reports=None):
        self.modes.append(mode)
        result = self.scans.pop(0)
        if isinstance(result, Exception):
            raise result
        if reports is not None:
            reports.append({"name": "GPU", "complete": not result[1], "fetched": len(result[0])})
        return result

    def worker(self, store=None, **kw):
        kw.setdefault("usage_fn", lambda: {"calls": 1, "daily_limit": 5000})
        return DealWorker(store=store or AlertStore(self.db), channels=[], scan_fn=self.scan,
                          auction_fn=lambda: [], revalidate=lambda listing, kind: listing,
                          triage_fn=lambda: EMPTY_TRIAGE,
                          inventory_fn=lambda listings: {}, clock=self.clock, interval_s=120, **kw)

    def feed_ids(self, now=None):
        feed = alert_store.read_scan_feed(self.db, self.clock() if now is None else now)
        return sorted(d["item_id"] for d in feed["listings"])

    def cycle(self, w, listings, errors=(), advance=60):
        self.scans.append((listings, list(errors)))
        summary = w.run_cycle()
        self.clock.t += advance
        return summary


class WorkerPublishTests(FeedBase):
    def test_first_cycle_is_full_and_publishes_rows_and_meta(self):
        w = self.worker()
        summary = self.cycle(w, [row("a", self.now), row("b", self.now, eligible=False)])
        self.assertEqual(self.modes, ["full"])
        self.assertEqual(summary["feed"]["written"], 2)
        feed = alert_store.read_scan_feed(self.db, self.clock())
        self.assertEqual(sorted(d["item_id"] for d in feed["listings"]), ["a", "b"])
        self.assertEqual(feed["meta"]["mode"], "full")
        self.assertEqual(feed["meta"]["status"], "complete")
        self.assertEqual(feed["meta"]["reports"][0]["name"], "GPU")
        self.assertEqual(feed["listings"][0]["feed_observed_at"], self.now)

    def test_fast_scan_keeps_unexpired_deals_it_did_not_see(self):
        w = self.worker()
        self.cycle(w, [row("a", self.now), row("b", self.now)])
        self.cycle(w, [row("c", self.clock())])
        self.assertEqual(self.modes, ["full", "fast_lane"])
        self.assertEqual(self.feed_ids(), ["a", "b", "c"])

    def test_newer_rejection_replaces_the_deal(self):
        w = self.worker()
        self.cycle(w, [row("a", self.now)])
        self.cycle(w, [row("a", self.clock(), eligible=False)])
        feed = alert_store.read_scan_feed(self.db, self.clock())
        self.assertIs(feed["listings"][0]["deal_decision"]["eligible"], False)

    def test_late_older_scan_cannot_undo_newer_rejection(self):
        store = AlertStore(self.db)
        store.publish_scan([("a", row("a", self.now, eligible=False))], self.now + 100,
                           {"mode": "fast_lane", "status": "complete", "finished_at": self.now + 110})
        store.publish_scan([("a", row("a", self.now))], self.now,
                           {"mode": "fast_lane", "status": "partial", "finished_at": self.now + 200})
        feed = store.scan_feed(self.now + 200)
        self.assertIs(feed["listings"][0]["deal_decision"]["eligible"], False)
        self.assertEqual(feed["meta"]["status"], "complete")  # the older scan's meta did not replace it

    def test_complete_full_scan_reconciles_but_partial_does_not(self):
        store = AlertStore(self.db)
        meta = {"mode": "full", "status": "complete", "finished_at": self.now}
        store.publish_scan([("a", row("a", self.now)), ("b", row("b", self.now))], self.now, meta)
        later = self.now + 60
        store.publish_scan([("a", row("a", later))], later, {**meta, "finished_at": later}, reconcile=False)
        self.assertEqual(self.feed_ids(later), ["a", "b"])
        store.publish_scan([("a", row("a", later + 60))], later + 60, {**meta, "finished_at": later + 60},
                           reconcile=True)
        self.assertEqual(self.feed_ids(later + 60), ["a"])

    def test_worker_reconciles_only_when_every_search_covered_its_window(self):
        w = self.worker()
        self.cycle(w, [row("a", self.now), row("b", self.now)], errors=["GPU: page budget"])
        self.assertEqual(self.feed_ids(), ["a", "b"])
        self.assertEqual(alert_store.read_scan_feed(self.db, self.clock())["meta"]["status"], "partial")
        self.cycle(w, [row("a", self.clock())])          # still full: no complete scan yet
        self.assertEqual(self.modes, ["full", "full"])
        self.assertEqual(self.feed_ids(), ["a"])

    def test_auction_rows_survive_full_reconcile_until_they_end(self):
        store = AlertStore(self.db)
        auction = {"item_id": "x", "title": "RTX 3070 auction", "buying_option": "AUCTION",
                   "end_date": iso(self.now + 300)}
        store.publish_scan([("x", auction)], self.now, {"mode": "fast_lane", "status": "complete"})
        store.publish_scan([], self.now + 60, {"mode": "full", "status": "complete"}, reconcile=True)
        self.assertEqual(self.feed_ids(self.now + 60), ["x"])
        self.assertEqual(self.feed_ids(self.now + 301), [])      # ended listings are not read

    def test_expired_and_rejected_rows_are_pruned_after_retention(self):
        store = AlertStore(self.db)
        meta = {"mode": "fast_lane", "status": "complete"}
        store.publish_scan([("old", row("old", self.now, ttl=60)), ("rej", row("rej", self.now, eligible=False)),
                            ("keep", row("keep", self.now, ttl=10 * 3600))], self.now, meta)
        later = self.now + alert_store.FEED_RETAIN_S + 1
        store.publish_scan([], later, meta)
        self.assertEqual(self.feed_ids(later), ["keep"])

    def test_duplicate_rows_in_one_scan_keep_the_eligible_cheapest_copy(self):
        w = self.worker()
        self.cycle(w, [row("a", self.now, eligible=False), row("a", self.now, delivered=15000),
                       row("a", self.now, delivered=17000)])
        listing = alert_store.read_scan_feed(self.db, self.clock())["listings"][0]
        self.assertEqual(listing["deal_decision"]["delivered_cents"], 15000)

    def test_failed_scan_records_meta_and_keeps_rows(self):
        w = self.worker()
        self.cycle(w, [row("a", self.now)])
        self.scans.append(RuntimeError("boom"))
        w.run_cycle()
        feed = alert_store.read_scan_feed(self.db, self.clock())
        self.assertEqual(feed["meta"]["status"], "failed")
        self.assertEqual([d["item_id"] for d in feed["listings"]], ["a"])

    def test_budget_skip_publishes_nothing(self):
        w = self.worker(usage_fn=lambda: {"calls": 5000, "daily_limit": 5000})
        summary = w.run_cycle()
        self.assertNotIn("feed", summary)
        self.assertEqual(self.modes, [])
        self.assertIsNone(alert_store.read_scan_feed(self.db, self.clock())["meta"])

    def test_publish_failure_does_not_stop_decisions_or_delivery(self):
        store = AlertStore(self.db)
        with mock.patch.object(store, "publish_scan", side_effect=sqlite3.OperationalError("disk full")):
            summary = self.cycle(self.worker(store=store), [row("a", self.now)])
        self.assertIn("error", summary["feed"])
        self.assertEqual(summary["processed"]["eligible"], 1)
        self.assertIn("delivery", summary)
        self.assertIn("scan feed", store.get_state("last_error")["error"])

    def test_legacy_scan_fn_without_reports_still_works(self):
        w = self.worker()
        w.scan_fn = lambda mode: ([row("a", self.now)], [])
        summary = w.run_cycle()
        self.assertEqual(summary["feed"]["written"], 1)


class RestartTests(FeedBase):
    def test_feed_survives_worker_and_store_restart(self):
        first = self.worker()
        self.cycle(first, [row("a", self.now)])
        first.store.release_lease("scanner", first.worker_id)   # clean shutdown, as run_forever does
        fresh = self.worker(store=AlertStore(self.db))      # new process: new store, new worker id
        self.cycle(fresh, [row("b", self.clock())])
        self.assertEqual(self.modes, ["full", "fast_lane"])  # last complete scan is durable
        self.assertEqual(self.feed_ids(), ["a", "b"])

    def test_reader_never_creates_the_database(self):
        missing = os.path.join(self.tmp.name, "nope", "monitoring.db")
        self.assertIsNone(alert_store.read_scan_feed(missing, self.now))
        self.assertFalse(os.path.exists(os.path.dirname(missing)))

    def test_reader_handles_a_database_from_before_the_feed_table(self):
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.commit()
        conn.close()
        self.assertIsNone(alert_store.read_scan_feed(self.db, self.now))
        AlertStore(self.db)   # the worker upgrades it on start
        self.assertEqual(alert_store.read_scan_feed(self.db, self.now), {"listings": [], "meta": None})


class AppMergeTests(FeedBase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.dict(app.SCAN_CACHE, at=0.0, result=None, clear=True),
                      mock.patch.object(app, "WORKER_FEED_DB", self.db),
                      mock.patch("app.current_decision_version", return_value=None),
                      mock.patch("app._annotate_inventory_matches", side_effect=lambda rows: rows),
                      mock.patch("app.scan_all", side_effect=AssertionError("no eBay calls")),
                      mock.patch("app.inventory.load_inventory", return_value=[])):
            patch.start()
            self.addCleanup(patch.stop)
        self.client = app.app.test_client()

    def test_tests_stay_isolated_without_an_explicit_path(self):
        with mock.patch.object(app, "WORKER_FEED_DB", None):
            self.assertIsNone(app._worker_feed_path())

    def test_cached_deals_and_assembly_show_worker_deals(self):
        self.cycle(self.worker(), [row("a", self.now), row("r", self.now, eligible=False)])
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["a"])
        self.assertEqual(body["diagnostics"]["rejected"], 1)
        self.assertEqual(body["scanned_at"], self.now)
        self.assertEqual(body["coverage"][0]["source"], "deal_worker")
        self.assertEqual(body["feed"]["state"], "deals")
        assembly = self.client.get("/api/assembly").get_json()
        self.assertEqual([d["item_id"] for d in assembly["listings"]], ["a"])
        self.assertEqual(assembly["scanned_at"], self.now)

    def test_no_web_cache_and_no_worker_feed_reads_as_not_scanned(self):
        assembly = self.client.get("/api/assembly").get_json()
        self.assertEqual(assembly["feed"]["state"], "not_scanned")
        self.assertIsNone(assembly["scanned_at"])

    def test_newer_worker_rejection_hides_older_web_deal(self):
        app.SCAN_CACHE.update(result=([row("a", self.now)], [], []), at=self.now - 600)
        self.cycle(self.worker(), [row("a", self.now, eligible=False)])
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual(body["listings"], [])
        self.assertEqual(body["diagnostics"]["rejected"], 1)

    def test_newer_web_rejection_hides_older_worker_deal(self):
        self.cycle(self.worker(), [row("a", self.now)])
        app.SCAN_CACHE.update(result=([row("a", self.now, eligible=False)], [], []), at=self.now + 600)
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual(body["listings"], [])
        self.assertEqual(body["scanned_at"], self.now + 600)
        self.assertNotIn("deal_worker", [r.get("source") for r in body["coverage"]])

    def test_fast_lane_seen_at_counts_as_the_web_observation_time(self):
        self.cycle(self.worker(), [row("a", self.now, eligible=False)])
        app.SCAN_CACHE.update(result=([row("a", self.now, seen_at=self.now + 30)], [], []), at=self.now - 600)
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["a"])

    def test_complete_web_scan_drops_older_worker_rows_it_did_not_see(self):
        self.cycle(self.worker(), [row("gone", self.now)])
        app.SCAN_CACHE.update(result=([row("b", self.now)], [], [{"name": "GPU", "complete": True}]),
                              at=self.now + 600)
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["b"])

    def test_partial_web_scan_keeps_older_worker_rows(self):
        self.cycle(self.worker(), [row("w", self.now)])
        app.SCAN_CACHE.update(result=([row("b", self.now)], [], [{"name": "GPU", "complete": False}]),
                              at=self.now + 600)
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual(sorted(d["item_id"] for d in body["listings"]), ["b", "w"])

    def test_newer_partial_worker_scan_reports_its_errors(self):
        app.SCAN_CACHE.update(result=([], [], []), at=self.now - 600)
        self.cycle(self.worker(), [row("r", self.now, eligible=False)], errors=["GPU: page budget"])
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual(body["errors"], ["Monitoring worker: GPU: page budget"])
        self.assertEqual(body["feed"]["state"], "scan_incomplete")

    def test_expired_worker_deal_is_counted_not_shown(self):
        self.cycle(self.worker(), [row("a", self.now, ttl=-1), row("b", self.now)])
        body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["b"])
        self.assertEqual(body["diagnostics"]["expired"], 1)

    def test_merge_does_not_touch_the_web_cache(self):
        web = ([row("b", self.now)], [], [])
        app.SCAN_CACHE.update(result=web, at=self.now - 600)
        self.cycle(self.worker(), [row("a", self.now)])
        self.client.get("/api/deals?cached=1")
        self.assertIs(app.SCAN_CACHE["result"], web)
        self.assertEqual(app.SCAN_CACHE["at"], self.now - 600)

    def test_unreadable_feed_falls_back_to_the_web_cache(self):
        app.SCAN_CACHE.update(result=([row("b", self.now)], [], []), at=self.now)
        with open(self.db, "w") as f:
            f.write("not a database")
        with mock.patch.object(app.app.logger, "exception"):
            body = self.client.get("/api/deals?cached=1").get_json()
        self.assertEqual([d["item_id"] for d in body["listings"]], ["b"])


if __name__ == "__main__":
    unittest.main()
