"""Monitoring worker, durable delivery and the deal_decision alert gate. No network, no real messages."""

from datetime import datetime, timedelta, timezone
import json
import os
import smtplib
import tempfile
import threading
import unittest
from unittest import mock

import requests

import alerts
import alert_store
from alert_store import AlertStore
import deal_worker
from deal_worker import DealWorker, DeliveryError, ListingGone, LogChannel, RevalidationDeferred

T0 = 1_800_000_000.0  # 2027-01-15 UTC, fixed test clock
EMPTY_TRIAGE = {"dismissed": {}, "bought": {}}


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def fixed(item_id="111", delivered=16000, market=20000, eligible=True, expires=T0 + 3600, **extra):
    listing = {
        "item_id": item_id, "title": f"EVGA RTX 3060 Ti 8GB #{item_id}", "price": delivered / 100 - 10,
        "shipping": 10.0, "listing_url": f"https://www.ebay.com/itm/{item_id}", "search": "GPU",
        "deal_decision": {
            "eligible": eligible, "variant": "RTX 3060 Ti 8GB", "delivered_cents": delivered,
            "market_cents": market, "discount_pct": round(100 * (market - delivered) / market, 2),
            "sample_count": 9, "expires_at": iso(expires), "max_delivered_cents": market * 90 // 100,
            "condition_evidence": [{"source": "description", "excerpt": "fully working, tested in games"}],
        },
    }
    listing.update(extra)
    return listing


def auction(item_id="a1", minutes_left=20, headroom=100.0):
    return {
        "item_id": item_id, "title": "RTX 3070 8GB", "price": 100.0, "shipping": 10.0, "tax": 8.0,
        "buying_option": "AUCTION", "end_date": iso(T0 + minutes_left * 60), "flip_ready": True,
        "parts": [{"part": "gpu", "model": "RTX 3070 8GB", "value": 220.0}], "flags": [],
        "local_flip": {"applicable": True, "max_auction_bid": 100.0 + headroom, "local_profit": 200.0},
    }


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "monitoring.db")
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def worker(self, channels, scan=None, revalidate=None, store=None, **kw):
        kw.setdefault("usage_fn", lambda: {"calls": 10, "daily_limit": 5000})
        return DealWorker(
            store=store or AlertStore(self.db), channels=channels,
            scan_fn=scan or (lambda mode: ([], [])), auction_fn=lambda: [],
            revalidate=revalidate or (lambda listing, kind: listing),
            triage_fn=lambda: EMPTY_TRIAGE, inventory_fn=lambda listings: {},
            clock=self.clock, interval_s=120, **kw)


class TestDecisionGate(unittest.TestCase):
    def decide(self, listing, now=T0):
        return alerts.alert_decision(listing, now=now, triage_state=EMPTY_TRIAGE)

    def test_eligible_decision_alerts(self):
        d = self.decide(fixed())
        self.assertTrue(d["alert"], d["reason"])
        self.assertEqual(d["kind"], "fixed")
        self.assertEqual(d["delivered_cents"], 16000)
        self.assertEqual(d["listing_key"], "111")

    def test_scanner_rejection_is_final_even_with_large_local_profit(self):
        listing = fixed(eligible=False, profit=500.0, confidence="high", flip_ready=True,
                        local_flip={"applicable": True, "is_local_deal": True, "local_profit": 400.0})
        self.assertFalse(self.decide(listing)["alert"])

    def test_legacy_profit_without_decision_never_alerts(self):
        legacy = {"item_id": "9", "title": "Ryzen 5 5600 + B550", "price": 120.0, "profit": 90.0,
                  "confidence": "high", "flip_ready": True,
                  "local_flip": {"applicable": True, "is_local_deal": True, "local_profit": 300.0}}
        d = self.decide(legacy)
        self.assertFalse(d["alert"])
        self.assertEqual(d["reason"], "no deal_decision")

    def test_contract_violations_reject(self):
        cases = {
            "expired": fixed(expires=T0 - 1),
            "naive time": fixed(),
            "float cents": fixed(),
            "bool eligible-ish": fixed(),
            "not below market": fixed(delivered=20000, market=20000),
            "no evidence": fixed(),
            "no market": fixed(),
        }
        cases["naive time"]["deal_decision"]["expires_at"] = "2027-01-15T10:00:00"
        cases["float cents"]["deal_decision"]["delivered_cents"] = 160.0
        cases["bool eligible-ish"]["deal_decision"]["eligible"] = 1
        cases["no evidence"]["deal_decision"]["condition_evidence"] = []
        cases["no market"]["deal_decision"]["market_cents"] = 0
        for name, listing in cases.items():
            with self.subTest(name):
                self.assertFalse(self.decide(listing)["alert"])

    def test_boundary_values_pass_through_unchanged(self):
        # $180.00 on $200 is eligible and $180.01 is not. The scanner decides; the gate must not round.
        at = fixed(delivered=18000)
        over = fixed(delivered=18001, eligible=False)
        self.assertTrue(self.decide(at)["alert"])
        self.assertFalse(self.decide(over)["alert"])

    def test_variation_is_part_of_the_key(self):
        self.assertEqual(alerts.listing_key(fixed(variation_id="v2")), "111:v2")

    def test_triage_hides_dismissed(self):
        tri = {"dismissed": {"111": {"price": 150.0}}, "bought": {}}
        self.assertFalse(alerts.alert_decision(fixed(), now=T0, triage_state=tri)["alert"])

    def test_auctions_use_their_own_gate(self):
        self.assertTrue(self.decide(auction())["alert"])
        self.assertFalse(self.decide(auction(minutes_left=80))["alert"])
        self.assertFalse(self.decide(auction(headroom=5.0))["alert"])
        # An eligible-looking deal_decision does not admit an auction outside its window.
        far = auction(minutes_left=80)
        far["deal_decision"] = fixed()["deal_decision"]
        self.assertFalse(self.decide(far)["alert"])

    def test_filter_candidates_ranks_by_discount_and_dedupes_by_cents(self):
        a, b = fixed("1", delivered=17000), fixed("2", delivered=15000)
        ids = [c["item_id"] for c in alerts.filter_alert_candidates([a, b], triage_state=EMPTY_TRIAGE, now=T0)]
        self.assertEqual(ids, ["2", "1"])
        sent = {"2": {"delivered_cents": 15000}}
        ids = [c["item_id"] for c in alerts.filter_alert_candidates([a, b], sent, EMPTY_TRIAGE, now=T0)]
        self.assertEqual(ids, ["1"])

    def test_real_decision_shape_is_accepted(self):
        listing = fixed()
        listing["deal_decision"].update(
            condition_evidence={"status": "seller_claims_working", "working": [
                {"source": "description", "text": "Works perfectly, tested in games"}],
                "faults": [], "note": "Seller claim, not an independent test. Bench test on receipt."},
            market={"age_days": 3, "snapshot_id": "gpu:rtx3060ti:2027-01-12"},
            cost={"assumptions": ["Sales tax estimated at 7.5%, rounded up."]},
            reasons=[], version=1)
        self.assertTrue(self.decide(listing)["alert"])
        plain = alerts.build_email_message([listing], {}, "a@b.c", "a@b.c").get_body(("plain",)).get_content()
        self.assertIn('description: "Works perfectly, tested in games"', plain)
        self.assertIn("newest 3 days old (snapshot gpu:rtx3060ti:2027-01-12)", plain)
        self.assertIn("Cost assumption: Sales tax estimated", plain)
        self.assertIn("Seller claim, not an independent test", plain)
        listing["deal_decision"]["condition_evidence"]["working"] = []
        self.assertFalse(self.decide(listing)["alert"])

    def test_decision_from_deal_decision_module_round_trips(self):
        import deal_decision
        from datetime import datetime as dt
        now = dt.fromtimestamp(T0, timezone.utc)
        listing = {"item_id": "777", "title": "EVGA RTX 3060 Ti 8GB", "price": 140.0, "shipping": 10.0,
                   "condition": "Used", "condition_id": "3000", "buying_options": ["FIXED_PRICE"],
                   "description": ["Fully working, tested in games for hours."],
                   "parts": [{"part": "gpu", "model": "RTX 3060 Ti 8GB", "value": 200.0}]}
        snap = {"credible": True, "reasons": [], "market_cents": 20000, "sample_count": 9,
                "recent_count": 2, "recent_median_cents": 20000, "age_days": 2,
                "snapshot_id": "s1", "valid_until": None}
        try:
            deal_decision.apply(listing, {"name": "GPU", "parts": ["gpu"], "required": ["gpu"]},
                                now=now, snapshot_fn=lambda part, model: snap)
        except Exception as exc:  # the scanner owner may change the module's inputs
            self.skipTest(f"deal_decision inputs changed: {exc}")
        if not listing["deal_decision"]["eligible"]:
            self.skipTest(f"fixture no longer qualifies: {listing['deal_decision']['reasons']}")
        d = alerts.alert_decision(listing, now=T0, triage_state=EMPTY_TRIAGE)
        self.assertTrue(d["alert"], d["reason"])
        self.assertEqual(d["delivered_cents"], listing["deal_decision"]["delivered_cents"])

    def test_messages_describe_the_market_rule(self):
        listing = fixed(delivered=16000)
        self.assertEqual(alerts.deal_summary(listing), "RTX 3060 Ti 8GB, $160.00 delivered, 20% below $200.00.")
        embed = alerts.build_discord_embed(listing, inv_reasons=["Finishes AM4 build"])
        self.assertIn({"name": "Limit", "value": "$180.00", "inline": True}, embed["fields"])
        self.assertIn("fully working", embed["description"])
        msg = alerts.build_email_message([listing], {"111": ["Finishes AM4 build"]}, "a@b.c", "a@b.c")
        plain = msg.get_body(preferencelist=("plain",)).get_content()
        self.assertIn("Market: 9 sold comps", plain)
        self.assertIn("Finishes AM4 build", plain)
        self.assertIn("https://www.ebay.com/itm/111", plain)

    def test_discount_display_never_rounds_up(self):
        listing = fixed()
        listing["deal_decision"]["discount_pct"] = 9.96
        self.assertIn("9.9% below", alerts.deal_summary(listing))


class TestStore(Base):
    def decision(self, listing):
        return alerts.alert_decision(listing, now=self.clock(), triage_state=EMPTY_TRIAGE)

    def test_decision_and_notifications_written_together(self):
        store = AlertStore(self.db)
        out = store.record_decision(self.decision(fixed()), fixed(), ["email", "discord"], T0)
        self.assertEqual(out["queued"], ["email", "discord"])
        self.assertEqual(store.decision("111")["eligible"], 1)
        self.assertEqual(len(store.notifications("111", "pending")), 2)

    def test_repeat_suppressed_until_meaningful_drop(self):
        store = AlertStore(self.db)
        w = self.worker([LogChannel("email")], store=store)
        w.process_listings([fixed(delivered=16000)])
        self.assertEqual(w.deliver_due()["sent"], 1)
        # Same price and a 3% drop stay quiet.
        self.assertEqual(w.process_listings([fixed(delivered=16000)])["queued"], 0)
        self.assertEqual(w.process_listings([fixed(delivered=15600)])["queued"], 0)
        # A 5% drop from the delivered price alerts again.
        self.assertEqual(w.process_listings([fixed(delivered=15200)])["queued"], 1)

    def test_requalifying_after_lapse_waits_for_cooldown(self):
        w = self.worker([LogChannel("email")])
        w.process_listings([fixed()])
        w.deliver_due()
        self.clock.t += 60
        w.process_listings([fixed(eligible=False)])
        self.clock.t += 3600
        self.assertEqual(w.process_listings([fixed(expires=self.clock.t + 3600)])["queued"], 0)
        self.clock.t = T0 + alert_store.REQUALIFY_COOLDOWN_S + 1
        self.assertEqual(w.process_listings([fixed(expires=self.clock.t + 3600)])["queued"], 1)

    def test_ineligible_update_cancels_queued_notification(self):
        w = self.worker([LogChannel("email")])
        w.process_listings([fixed()])
        w.process_listings([fixed(eligible=False)])
        self.assertEqual(len(w.store.notifications("111", "cancelled")), 1)
        self.assertEqual(w.deliver_due()["sent"], 0)

    def test_expired_decisions_cancel_pending(self):
        w = self.worker([LogChannel("email")])
        w.process_listings([fixed(expires=T0 + 60)])
        self.clock.t += 61
        self.assertEqual(w.store.expire(self.clock()), 1)

    def test_expired_then_redecided_listing_is_requeued(self):
        channel = LogChannel("email", fail=lambda l: DeliveryError("down"))
        w = self.worker([channel])
        w.process_listings([fixed(expires=T0 + 1800)])
        w.deliver_due()                       # retry scheduled
        self.clock.t += 1801
        w.store.expire(self.clock())          # decision TTL passed
        self.assertEqual(w.store.notifications("111")[0]["status"], "cancelled")
        channel.fail = None
        self.assertEqual(w.process_listings([fixed(expires=self.clock.t + 1800)])["queued"], 1)
        self.assertEqual(w.deliver_due()["sent"], 1)
        self.assertEqual(len(w.store.notifications("111")), 1)

    def test_failed_revision_is_not_requeued_every_scan(self):
        w = self.worker([LogChannel("discord", fail=lambda l: DeliveryError("404", transient=False))])
        w.process_listings([fixed()])
        w.deliver_due()
        self.assertEqual(w.process_listings([fixed()])["queued"], 0)

    def test_scan_lease_is_exclusive_until_expiry(self):
        store = AlertStore(self.db)
        self.assertTrue(store.acquire_lease("scanner", "a", T0, 60))
        self.assertFalse(store.acquire_lease("scanner", "b", T0 + 10, 60))
        self.assertTrue(store.acquire_lease("scanner", "a", T0 + 10, 60))
        self.assertTrue(store.acquire_lease("scanner", "b", T0 + 71, 60))


class TestDelivery(Base):
    def test_restart_delivers_queued_alert_exactly_once(self):
        first = self.worker([LogChannel("email")])
        first.process_listings([fixed()])
        del first  # process exits before delivering
        restarted_channel = LogChannel("email")
        restarted = self.worker([restarted_channel])
        self.assertEqual(restarted.deliver_due()["sent"], 1)
        self.assertEqual(restarted.deliver_due()["sent"], 0)
        restarted.process_listings([fixed()])
        self.assertEqual(restarted.deliver_due()["sent"], 0)
        self.assertEqual(len(restarted_channel.sent), 1)

    def test_simultaneous_workers_never_send_the_same_notification_twice(self):
        seed = self.worker([LogChannel("email")])
        seed.process_listings([fixed(str(i)) for i in range(30)])
        sent, lock = [], threading.Lock()

        class Recording(LogChannel):
            def send(self, listing, inv_reasons=None):
                with lock:
                    sent.append(listing["item_id"])

        workers = [self.worker([Recording("email")], worker_id=f"w{i}", max_sends_per_channel=100)
                   for i in range(4)]
        threads = [threading.Thread(target=w.deliver_due) for w in workers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(sent), sorted(str(i) for i in range(30)))

    def test_second_worker_skips_scanning_while_lease_held(self):
        scans = []
        a = self.worker([], scan=lambda mode: scans.append("a") or ([], []), worker_id="a")
        b = self.worker([], scan=lambda mode: scans.append("b") or ([], []), worker_id="b")
        a.run_cycle()
        summary = b.run_cycle()
        self.assertEqual(scans, ["a"])
        self.assertIn("lease held by a", summary["coverage"]["message"])

    def test_sold_item_is_cancelled_not_sent(self):
        def gone(listing, kind):
            raise ListingGone("listing sold or ended")
        channel = LogChannel("email")
        w = self.worker([channel], revalidate=gone)
        w.process_listings([fixed()])
        self.assertEqual(w.deliver_due()["cancelled"], 1)
        self.assertEqual(channel.sent, [])
        self.assertIn("sold", w.store.notifications("111")[0]["note"])

    def test_revalidated_listing_that_lost_eligibility_is_cancelled(self):
        w = self.worker([LogChannel("email")], revalidate=lambda listing, kind: fixed(eligible=False))
        w.process_listings([fixed()])
        self.assertEqual(w.deliver_due()["cancelled"], 1)

    def test_one_failing_channel_does_not_resend_the_others(self):
        email = LogChannel("email", fail=lambda l: DeliveryError("SMTP timeout"))
        discord = LogChannel("discord")
        w = self.worker([email, discord])
        w.process_listings([fixed()])
        first = w.deliver_due()
        self.assertEqual(first["sent_by_channel"], {"email": 0, "discord": 1})
        self.assertEqual(first["retry"], 1)
        row = w.store.notifications("111", "pending")[0]
        self.assertEqual(row["channel"], "email")
        self.assertEqual(row["next_attempt_at"], T0 + deal_worker.RETRY_BASE_S)
        # Before backoff ends nothing is due. After it, only email is retried.
        self.assertEqual(w.deliver_due()["sent"], 0)
        email.fail = None
        self.clock.t += deal_worker.RETRY_BASE_S
        self.assertEqual(w.deliver_due()["sent_by_channel"], {"email": 1, "discord": 0})
        self.assertEqual(len(discord.sent), 1)
        outcomes = [(a["channel"], a["outcome"]) for a in w.store.attempts()]
        self.assertEqual(outcomes, [("email", "retry"), ("discord", "sent"), ("email", "sent")])

    def test_retries_back_off_then_fail_permanently(self):
        email = LogChannel("email", fail=lambda l: DeliveryError("server busy"))
        w = self.worker([email])
        w.process_listings([fixed(expires=T0 + 10 * 86400)])
        delays = []
        for _ in range(deal_worker.MAX_ATTEMPTS):
            w.deliver_due()
            rows = w.store.notifications("111")
            if rows[0]["status"] == "failed":
                break
            delays.append(rows[0]["next_attempt_at"] - self.clock.t)
            self.clock.t = rows[0]["next_attempt_at"]
        self.assertEqual(delays, [60, 120, 240, 480, 960])
        self.assertEqual(w.store.notifications("111")[0]["status"], "failed")
        health = deal_worker.health(store=w.store, now=self.clock.t)
        self.assertTrue(health["last_delivery_failure"]["final"])
        self.assertEqual(health["last_delivery_failure"]["channel"], "email")

    def test_permanent_channel_error_fails_immediately(self):
        w = self.worker([LogChannel("discord", fail=lambda l: DeliveryError("404", transient=False))])
        w.process_listings([fixed()])
        self.assertEqual(w.deliver_due()["failed"], 1)

    def test_rate_limit_retry_after_is_respected(self):
        w = self.worker([LogChannel("discord", fail=lambda l: DeliveryError("429", retry_after=900))])
        w.process_listings([fixed()])
        w.deliver_due()
        self.assertEqual(w.store.notifications("111")[0]["next_attempt_at"], T0 + 900)

    def test_quota_deferred_revalidation_does_not_spend_attempts(self):
        def deferred(listing, kind):
            raise RevalidationDeferred("budget")
        w = self.worker([LogChannel("email")], revalidate=deferred)
        w.process_listings([fixed()])
        w.deliver_due()
        row = w.store.notifications("111")[0]
        self.assertEqual((row["status"], row["attempts"]), ("pending", 0))

    def test_expired_claim_is_reclaimed_and_marked_uncertain(self):
        store = AlertStore(self.db)
        w = self.worker([LogChannel("email")], store=store)
        w.process_listings([fixed()])
        claimed = store.claim_next("crashed", ["email"], T0, claim_ttl_s=30)
        self.assertIsNotNone(claimed)
        self.assertIsNone(store.claim_next("other", ["email"], T0 + 10))
        again = store.claim_next("other", ["email"], T0 + 31)
        self.assertEqual((again["id"], again["uncertain"]), (claimed["id"], 1))
        # The crashed worker can no longer record an outcome over the new claim.
        self.assertFalse(store.complete(claimed["id"], "crashed", "sent", T0 + 32))

    def test_per_cycle_channel_cap(self):
        channel = LogChannel("email")
        w = self.worker([channel], max_sends_per_channel=2)
        w.process_listings([fixed(str(i)) for i in range(5)])
        self.assertEqual(w.deliver_due()["sent"], 2)
        self.assertEqual(w.deliver_due()["sent"], 2)

    def test_build_only_mode_requires_inventory_match(self):
        w = self.worker([LogChannel("email")], build_only=True)
        w.inventory_fn = lambda listings: {"2": ["Finishes AM4 build"]}
        out = w.process_listings([fixed("1"), fixed("2")])
        self.assertEqual(out["queued"], 1)
        self.assertEqual(w.store.notifications()[0]["listing_key"], "2")
        self.assertEqual(w.store.notifications()[0]["payload"]["_inv_reasons"], ["Finishes AM4 build"])

    def test_duplicate_listing_across_searches_queues_once(self):
        w = self.worker([LogChannel("email")])
        out = w.process_listings([fixed(search="GPU"), fixed(search="Fast GPU")])
        self.assertEqual(out["queued"], 1)

    def test_check_and_send_alerts_uses_durable_queue(self):
        channel = LogChannel("email")
        store = AlertStore(self.db)
        with mock.patch.object(deal_worker, "default_triage", return_value=EMPTY_TRIAGE), \
                mock.patch.object(deal_worker, "default_inventory_matcher", return_value={}):
            res = alerts.check_and_send_alerts([fixed(expires=9_999_999_999)], store=store, channels=[channel],
                                               revalidate=lambda l, k: l)
            again = alerts.check_and_send_alerts([fixed(expires=9_999_999_999)], store=store, channels=[channel],
                                                 revalidate=lambda l, k: l)
        self.assertEqual((res["configured"], res["candidates"], res["sent"], res["channels"]),
                         (True, 1, 1, ["email"]))
        self.assertEqual((again["queued"], again["sent"]), (0, 0))


class TestCycleAndHealth(Base):
    def test_first_cycle_reconciles_with_full_scan_then_uses_fast_lane(self):
        modes = []
        w = self.worker([LogChannel("email")], scan=lambda mode: modes.append(mode) or ([fixed()], []))
        w.run_cycle()
        self.clock.t += 120
        w.run_cycle()
        self.clock.t += 3600  # missed window
        w.run_cycle()
        self.assertEqual(modes, ["full", "fast_lane", "full"])

    def test_partial_coverage_is_visible(self):
        w = self.worker([LogChannel("email")], scan=lambda mode: ([fixed()], ["GPU search: HTTP 500"]))
        summary = w.run_cycle()
        self.assertEqual(summary["coverage"]["status"], "partial")
        self.assertEqual(summary["delivery"]["sent"], 1)
        h = deal_worker.health(store=w.store, now=self.clock.t)
        self.assertTrue(h["partial_coverage"])
        self.assertEqual(h["status"], "degraded")
        self.assertIn("HTTP 500", h["last_scan"]["errors"][0])
        self.assertIsNone(h["last_success_at"])

    def test_quota_interruption_skips_scan_and_backs_off(self):
        scans = []
        w = self.worker([LogChannel("email")], scan=lambda mode: scans.append(mode) or ([], []),
                        usage_fn=lambda: {"calls": 5000, "daily_limit": 5000})
        summary = w.run_cycle()
        self.assertEqual(scans, [])
        self.assertEqual(summary["coverage"]["status"], "skipped")
        self.assertEqual(summary["next_sleep_s"], 600)
        self.assertIn("budget", deal_worker.health(store=w.store, now=self.clock.t)["coverage_message"])

    def test_scan_exception_still_delivers_queue(self):
        w = self.worker([LogChannel("email")])
        w.process_listings([fixed()])
        w.scan_fn = mock.Mock(side_effect=RuntimeError("boom"))
        summary = w.run_cycle()
        self.assertEqual(summary["coverage"]["status"], "failed")
        self.assertEqual(summary["delivery"]["sent"], 1)

    def test_health_is_json_safe_and_tracks_staleness(self):
        w = self.worker([LogChannel("email")], scan=lambda mode: ([fixed()], []))
        w.run_cycle()
        h = alerts.worker_health(store=w.store, now=self.clock.t)
        json.dumps(h, allow_nan=False)
        self.assertEqual(h["status"], "ok", h["issues"])
        self.assertEqual(h["heartbeat_at"], iso(T0))
        self.assertEqual(h["last_success_at"], iso(T0))
        self.assertEqual(h["channels"], ["email"])
        self.assertEqual(h["queue"]["by_channel"], {"email": {"sent": 1}})
        stale = alerts.worker_health(store=w.store, now=self.clock.t + 3600)
        self.assertEqual(stale["status"], "stale")
        json.dumps(stale, allow_nan=False)

    def test_health_reports_oldest_unprocessed(self):
        w = self.worker([LogChannel("email", fail=lambda l: DeliveryError("down"))])
        w.process_listings([fixed(expires=T0 + 86400)])
        w.heartbeat(T0)
        h = deal_worker.health(store=w.store, now=T0 + 30)
        self.assertEqual(h["oldest_unprocessed_at"], iso(T0))
        self.assertEqual(h["oldest_unprocessed_age_s"], 30)

    def test_health_without_database_does_not_create_it(self):
        path = os.path.join(self.tmp.name, "missing.db")
        h = deal_worker.health(db_path=path)
        self.assertEqual(h["status"], "never_ran")
        self.assertFalse(os.path.exists(path))
        json.dumps(h, allow_nan=False)

    def test_health_never_raises(self):
        broken = mock.Mock()
        broken.get_state.side_effect = RuntimeError("disk gone")
        h = deal_worker.health(store=broken, now=T0)
        self.assertEqual(h["status"], "unknown")
        json.dumps(h, allow_nan=False)


class Resp:
    def __init__(self, status, headers=None, body=None):
        self.status_code, self.headers, self._body, self.text = status, headers or {}, body or {}, ""

    def json(self):
        return self._body


class TestChannels(unittest.TestCase):
    def send_discord(self, post):
        deal_worker.DiscordChannel("https://discord.invalid/webhook", post=post).send(fixed())

    def test_discord_status_mapping(self):
        self.send_discord(lambda *a, **k: Resp(204))
        with self.assertRaises(DeliveryError) as rate:
            self.send_discord(lambda *a, **k: Resp(429, {"Retry-After": "7"}))
        self.assertEqual((rate.exception.transient, rate.exception.retry_after), (True, 7.0))
        with self.assertRaises(DeliveryError) as server:
            self.send_discord(lambda *a, **k: Resp(503))
        self.assertTrue(server.exception.transient)
        with self.assertRaises(DeliveryError) as gone:
            self.send_discord(lambda *a, **k: Resp(404))
        self.assertFalse(gone.exception.transient)

        def timeout(*a, **k):
            raise requests.Timeout("read timed out")
        with self.assertRaises(DeliveryError) as slow:
            self.send_discord(timeout)
        self.assertTrue(slow.exception.transient)
        self.assertIn("may have accepted", str(slow.exception))

    def test_email_error_mapping(self):
        settings = {"user": "u@example.invalid", "password": "x", "recipient": "u@example.invalid",
                    "host": "smtp.invalid", "port": 465}

        def smtp_raising(exc):
            smtp = mock.MagicMock()
            smtp.__enter__.return_value = smtp
            smtp.login.side_effect = exc
            return lambda: smtp

        with self.assertRaises(DeliveryError) as auth:
            deal_worker.EmailChannel(settings, smtp_raising(smtplib.SMTPAuthenticationError(535, b"bad"))).send(fixed())
        self.assertFalse(auth.exception.transient)
        with self.assertRaises(DeliveryError) as drop:
            deal_worker.EmailChannel(settings, smtp_raising(smtplib.SMTPServerDisconnected("gone"))).send(fixed())
        self.assertTrue(drop.exception.transient)

        ok = mock.MagicMock()
        ok.__enter__.return_value = ok
        deal_worker.EmailChannel(settings, lambda: ok).send(fixed(), ["Finishes AM4 build"])
        self.assertIn("Finishes AM4 build", ok.send_message.call_args[0][0].get_body(("plain",)).get_content())

    def test_channels_from_env(self):
        self.assertEqual(deal_worker.channels_from_env({}), [])
        names = [c.name for c in deal_worker.channels_from_env(
            {"ALERT_EMAIL_USER": "u@example.invalid", "ALERT_EMAIL_APP_PASSWORD": "p",
             "DISCORD_WEBHOOK_URL": "https://discord.invalid/x"})]
        self.assertEqual(names, ["email", "discord"])
        dry = deal_worker.channels_from_env({"ALERT_DRY_RUN": "1", "DISCORD_WEBHOOK_URL": "https://discord.invalid/x"})
        self.assertEqual([c.name for c in dry], ["dry-run"])

    def test_in_process_poller_is_opt_in(self):
        with mock.patch.dict(os.environ, {"DEAL_WORKER_IN_PROCESS": ""}):
            self.assertFalse(alerts.start_background_poller())


class TestDefaultRevalidate(unittest.TestCase):
    def setUp(self):
        import scanner
        patcher = mock.patch.object(scanner, "revalidate_listing", None, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        budget = mock.patch("ebay_api.budget_exhausted", return_value=False)
        budget.start()
        self.addCleanup(budget.stop)

    def test_unchanged_price_keeps_listing(self):
        listing = fixed()
        with mock.patch("ebay_api.get_item", return_value={"price": listing["price"], "shipping": 10.0}):
            self.assertIs(deal_worker.default_revalidate(listing, "fixed"), listing)

    def test_price_change_or_unknown_shipping_cancels(self):
        listing = fixed()
        for fresh in ({"price": listing["price"] + 5, "shipping": 10.0}, {"price": listing["price"], "shipping": None}):
            with self.subTest(fresh=fresh), mock.patch("ebay_api.get_item", return_value=fresh):
                with self.assertRaises(ListingGone):
                    deal_worker.default_revalidate(listing, "fixed")

    def test_ended_listing_cancels(self):
        with mock.patch("ebay_api.get_item", side_effect=ValueError("eBay couldn't find that listing. It may have ended.")):
            with self.assertRaises(ListingGone):
                deal_worker.default_revalidate(fixed(), "fixed")

    def test_network_error_defers(self):
        with mock.patch("ebay_api.get_item", side_effect=requests.ConnectionError("offline")):
            with self.assertRaises(RevalidationDeferred):
                deal_worker.default_revalidate(fixed(), "fixed")

    def test_budget_exhausted_defers(self):
        with mock.patch("ebay_api.budget_exhausted", return_value=True):
            with self.assertRaises(RevalidationDeferred):
                deal_worker.default_revalidate(fixed(), "fixed")

    def test_scanner_hook_takes_precedence(self):
        import scanner
        fresh = fixed(delivered=15000)
        with mock.patch.object(scanner, "revalidate_listing", return_value=fresh, create=True):
            self.assertIs(deal_worker.default_revalidate(fixed(), "fixed"), fresh)
        with mock.patch.object(scanner, "revalidate_listing", return_value=None, create=True):
            with self.assertRaises(ListingGone):
                deal_worker.default_revalidate(fixed(), "fixed")


if __name__ == "__main__":
    unittest.main()
