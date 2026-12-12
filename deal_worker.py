"""
Standalone deal monitoring worker with durable notification delivery.

Runs independently of the web server. Each cycle it:
  1. writes a heartbeat,
  2. takes the single-scanner lease (other workers only deliver),
  3. scans unless the daily eBay budget is spent, and runs a full
     reconciliation scan when the last complete scan is too old,
  4. publishes the scan to the shared scan feed that the web app reads,
     then stores each listing's alert decision and queues one notification per
     channel in the same transaction,
  5. cancels notifications whose decision expired,
  6. claims due notifications one at a time, revalidates the listing, sends,
     and records each channel's outcome with retries and backoff.

Usage:
  python deal_worker.py              run until stopped
  python deal_worker.py --once       run one cycle
  python deal_worker.py --dry-run    print alerts instead of sending them
  python deal_worker.py --health     print health JSON
"""

import argparse
from collections import Counter
import inspect
from datetime import datetime, timezone
import json
import os
import smtplib
import socket
import threading
import time
import uuid

import requests
from dotenv import load_dotenv

import alerts
from alert_store import AlertStore, DEFAULT_DB
import config

RETRY_BASE_S = 60
RETRY_MAX_S = 3600
MAX_ATTEMPTS = 6
CLAIM_TTL_S = 300
REVALIDATE_RESERVE = 25          # leave this many Browse calls unspent for revalidation
AUCTION_RESERVE = 50
SCAN_LEASE = "scanner"


def _interval_s():
    return max(60, int(getattr(config, "ALERT_POLL_MINUTES", 2) * 60))


def _iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------ errors
class DeliveryError(Exception):
    """A channel failed. transient=True retries with backoff; False fails the notification."""

    def __init__(self, message, transient=True, retry_after=None):
        super().__init__(message)
        self.transient = transient
        self.retry_after = retry_after


class ListingGone(Exception):
    """Revalidation found the listing sold, ended, changed or unverifiable. Cancels the notification."""


class RevalidationDeferred(Exception):
    """Revalidation could not run now (quota, network). Retries without spending an attempt."""


# ---------------------------------------------------------------- channels
class DiscordChannel:
    name = "discord"

    def __init__(self, webhook_url, post=None):
        self.webhook_url = webhook_url
        self._post = post or requests.post

    def send(self, listing, inv_reasons=None):
        embed = alerts.build_discord_embed(listing, inv_reasons=inv_reasons)
        try:
            resp = self._post(self.webhook_url, json={"embeds": [embed]}, timeout=15)
        except requests.Timeout as exc:
            raise DeliveryError(f"Discord timed out; it may have accepted the message: {exc}") from exc
        except requests.RequestException as exc:
            raise DeliveryError(f"Discord request failed: {exc}") from exc
        if 200 <= resp.status_code < 300:
            return
        detail = (getattr(resp, "text", "") or "")[:200]
        if resp.status_code == 429:
            retry_after = None
            try:
                retry_after = float(resp.headers.get("Retry-After") or resp.json().get("retry_after"))
            except (TypeError, ValueError, AttributeError):
                pass
            raise DeliveryError(f"Discord rate limited: {detail}", retry_after=retry_after)
        if resp.status_code >= 500:
            raise DeliveryError(f"Discord {resp.status_code}: {detail}")
        raise DeliveryError(f"Discord rejected the message ({resp.status_code}): {detail}", transient=False)


class EmailChannel:
    name = "email"

    def __init__(self, settings, smtp_factory=None):
        self.settings = settings
        self._smtp = smtp_factory or (lambda: smtplib.SMTP_SSL(settings["host"], settings["port"], timeout=20))

    def send(self, listing, inv_reasons=None):
        s = self.settings
        msg = alerts.build_email_message([listing], {alerts.listing_key(listing): inv_reasons or []},
                                         s["user"], s["recipient"])
        try:
            with self._smtp() as smtp:
                smtp.login(s["user"], s["password"])
                smtp.send_message(msg)
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused,
                smtplib.SMTPSenderRefused) as exc:
            raise DeliveryError(f"Email rejected: {exc}", transient=False) from exc
        except (smtplib.SMTPException, OSError, socket.timeout) as exc:
            raise DeliveryError(f"Email send failed; it may have been accepted: {exc}") from exc


class LogChannel:
    """Prints alerts and keeps them in memory. Never touches the network."""

    def __init__(self, name="dry-run", fail=None):
        self.name = name
        self.sent = []
        self.fail = fail   # optional callable(listing) -> DeliveryError | None, for tests

    def send(self, listing, inv_reasons=None):
        if self.fail is not None:
            err = self.fail(listing)
            if err is not None:
                raise err
        self.sent.append({"listing_key": alerts.listing_key(listing), "summary": alerts.deal_summary(listing),
                          "inv_reasons": list(inv_reasons or [])})
        print(f"[{self.name}] {alerts.deal_summary(listing)} {listing.get('listing_url') or ''}")


def channels_from_env(env=None, webhook_url=None):
    """Channels configured in the environment. ALERT_DRY_RUN=1 replaces them with a print-only channel."""
    env = os.environ if env is None else env
    if env.get("ALERT_DRY_RUN") == "1":
        return [LogChannel()]
    out = []
    email = alerts.email_settings(env)
    if email["user"] and email["password"] and email["recipient"]:
        out.append(EmailChannel(email))
    url = webhook_url if webhook_url is not None else env.get("DISCORD_WEBHOOK_URL", "").strip()
    if url:
        out.append(DiscordChannel(url))
    return out


# ------------------------------------------------------------ revalidation
def default_revalidate(listing, kind):
    """Recheck a listing right before sending.

    Auctions: return the stored listing; alert_decision re-applies the time window.
    Fixed price: use scanner.revalidate_listing(listing) when the scanner provides it
    (it must return the listing with a fresh deal_decision, or None when gone).
    Otherwise fetch the item from eBay and keep the stored decision only if the
    price and shipping are unchanged.
    """
    if kind == "auction":
        return listing
    import scanner
    hook = getattr(scanner, "revalidate_listing", None)
    if callable(hook):
        fresh = hook(listing)
        if fresh is None:
            raise ListingGone("listing sold or ended")
        return fresh

    import ebay_api
    if ebay_api.budget_exhausted(reserve=REVALIDATE_RESERVE):
        raise RevalidationDeferred("daily eBay API budget reserved; revalidation postponed")
    target = listing.get("listing_url") or str(listing.get("item_id") or "")
    try:
        fresh = ebay_api.get_item(target)
    except ValueError as exc:
        text = str(exc).lower()
        if "ended" in text or "couldn't find" in text:
            raise ListingGone("listing sold or ended") from exc
        raise ListingGone(f"could not confirm availability: {exc}") from exc
    except Exception as exc:
        raise RevalidationDeferred(f"revalidation failed: {exc}") from exc
    old = alerts._cents(listing.get("price")), alerts._cents(listing.get("shipping"))
    new = alerts._cents(fresh.get("price")), alerts._cents(fresh.get("shipping"))
    if fresh.get("shipping") is None or old != new:
        raise ListingGone("price or shipping changed; waiting for the next scan to re-decide")
    return listing


def default_scan(mode, reports=None):
    import scanner
    return scanner.scan_all(reports=reports) if mode == "full" else scanner.scan_fast_lane(reports=reports)


def _covers_everything(coverage):
    """A full scan with no errors whose every search report (if any) covered its window."""
    return (coverage["mode"] == "full" and coverage["status"] == "complete"
            and all(r.get("complete") is not False for r in coverage.get("reports") or []))


def _accepts_reports(fn):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "reports" in params or any(p.kind is p.VAR_KEYWORD for p in params.values())


def default_usage():
    import ebay_api
    return ebay_api.get_api_usage()


def default_auctions():
    import ebay_api
    if ebay_api.budget_exhausted(reserve=AUCTION_RESERVE):
        return []
    return alerts.scan_ending_auctions_watchlist()


def default_inventory_matcher(listings):
    """Map listing_key -> inventory reasons. Errors leave reasons empty."""
    try:
        import inventory
        matches = inventory.suggest_purchases(inventory.load_inventory(), listings, limit=50)
    except Exception:
        return {}
    by_id = {}
    for m in matches:
        key = alerts.listing_key(m)
        if key:
            by_id[key] = list(m.get("reasons") or [])
    return by_id


def default_triage():
    import triage
    return triage.load_triage()


# ------------------------------------------------------------------ worker
class DealWorker:
    def __init__(self, store=None, channels=None, scan_fn=None, auction_fn=None, revalidate=None,
                 usage_fn=None, triage_fn=None, inventory_fn=None, on_listings=None, clock=time.time,
                 worker_id=None, interval_s=None, build_only=None, max_sends_per_channel=None,
                 auction_every=None, reconcile_after_s=None):
        self.store = store or AlertStore()
        self.channels = list(channels_from_env() if channels is None else channels)
        self.scan_fn = scan_fn or default_scan
        self.auction_fn = auction_fn if auction_fn is not None else default_auctions
        self.revalidate = revalidate or default_revalidate
        self.usage_fn = usage_fn or default_usage
        self.triage_fn = triage_fn or default_triage
        self.inventory_fn = inventory_fn or default_inventory_matcher
        self.on_listings = on_listings
        self.clock = clock
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.interval_s = interval_s or _interval_s()
        self.build_only = (os.getenv("ALERT_MODE") == "build_only") if build_only is None else build_only
        self.max_sends = max_sends_per_channel or int(getattr(config, "ALERT_MAX_PER_RUN", 10))
        self.auction_every = auction_every or max(1, int(getattr(config, "AUCTION_POLL_EVERY_N", 3)))
        self.reconcile_after_s = reconcile_after_s or max(900, 5 * self.interval_s)
        self.cycle = 0

    # ---------------------------------------------------------------- cycle
    def heartbeat(self, now):
        self.store.set_state("heartbeat", {"at": now, "worker_id": self.worker_id, "pid": os.getpid(),
                                           "cycle": self.cycle, "interval_s": self.interval_s,
                                           "channels": [c.name for c in self.channels]})

    def run_cycle(self):
        now = self.clock()
        self.heartbeat(now)
        summary = {"worker_id": self.worker_id, "scanned": False, "coverage": None,
                   "next_sleep_s": self.interval_s}
        if self.store.acquire_lease(SCAN_LEASE, self.worker_id, now, ttl_s=3 * self.interval_s):
            coverage, listings = self._scan(now)
            summary["scanned"] = coverage["status"] != "skipped"
            summary["coverage"] = coverage
            summary["next_sleep_s"] = self._sleep_for(coverage)
            if summary["scanned"]:
                summary["feed"] = self.publish_feed(coverage, listings)
            if listings:
                if callable(self.on_listings):
                    try:
                        self.on_listings(listings)
                    except Exception as exc:
                        print(f"[deal-worker] cache publish error: {exc}")
                summary["processed"] = self.process_listings(listings)
        else:
            holder = self.store.lease_holder(SCAN_LEASE) or {}
            summary["coverage"] = {"status": "skipped", "message": f"scan lease held by {holder.get('owner')}"}
        summary["expired"] = self.store.expire(self.clock())
        summary["delivery"] = self.deliver_due()
        self.cycle += 1
        self.heartbeat(self.clock())
        return summary

    def _scan(self, now):
        coverage = {"status": "complete", "mode": "fast_lane", "started_at": now, "finished_at": None,
                    "listings": 0, "auctions": 0, "errors": [], "message": "", "gap_s": None}
        try:
            usage = self.usage_fn()
            limit = max(1, int(usage.get("daily_limit") or 1))
            coverage["api_calls"], coverage["api_limit"] = int(usage.get("calls") or 0), limit
        except Exception as exc:
            usage, limit = {"calls": 0}, 1
            coverage["errors"].append(f"API usage unavailable: {exc}")
        if coverage.get("api_calls", 0) >= limit and "api_limit" in coverage:
            coverage.update(status="skipped", finished_at=self.clock(),
                            message="Daily eBay API budget spent. Scanning paused until it resets.")
            self.store.set_state("last_scan", coverage)
            return coverage, []

        last_ok = self.store.get_state("last_successful_scan") or {}
        if last_ok.get("at") is not None:
            coverage["gap_s"] = round(now - last_ok["at"], 1)
        if last_ok.get("at") is None or now - last_ok["at"] > self.reconcile_after_s:
            coverage["mode"] = "full"
            coverage["message"] = "Reconciliation scan: no complete scan recently."

        listings = []
        reports = []
        try:
            if _accepts_reports(self.scan_fn):
                result = self.scan_fn(coverage["mode"], reports=reports)
            else:
                result = self.scan_fn(coverage["mode"])
            found, errors = (result[0], result[1]) if isinstance(result, tuple) else (result, [])
            listings.extend(found or [])
            coverage["errors"].extend(str(e) for e in (errors or []))
        except Exception as exc:
            coverage["errors"].append(f"scan failed: {exc}")
            coverage["status"] = "failed"
        coverage["listings"] = len(listings)
        coverage["reports"] = [r for r in reports if isinstance(r, dict)]

        if self.cycle % self.auction_every == 0 and self.auction_fn:
            try:
                auctions = self.auction_fn() or []
                coverage["auctions"] = len(auctions)
                listings.extend(auctions)
            except Exception as exc:
                coverage["errors"].append(f"auction scan failed: {exc}")

        if coverage["status"] != "failed" and coverage["errors"]:
            coverage["status"] = "partial"
        if coverage["status"] in ("partial", "failed"):
            coverage["message"] = (coverage["message"] + " " if coverage["message"] else "") + \
                f"Coverage incomplete: {len(coverage['errors'])} search error(s)."
        coverage["errors"] = coverage["errors"][:20]
        coverage["finished_at"] = self.clock()
        self.store.set_state("last_scan", coverage)
        if coverage["status"] == "complete":
            self.store.set_state("last_successful_scan", {"at": coverage["finished_at"], "mode": coverage["mode"]})
        return coverage, listings

    def publish_feed(self, coverage, listings):
        """Share this scan with the web app. Research and delivery do not depend on it, so a
        failure is recorded and the cycle continues."""
        meta = {"source": "deal_worker", "worker_id": self.worker_id, "mode": coverage["mode"],
                "status": coverage["status"], "finished_at": coverage["finished_at"],
                "listings": coverage["listings"], "auctions": coverage["auctions"],
                "errors": list(coverage["errors"]), "reports": coverage.get("reports") or [],
                "message": coverage["message"]}
        try:
            entries = [(alerts.listing_key(d), d) for d in listings if isinstance(d, dict)]
            return self.store.publish_scan(entries, coverage["started_at"], meta,
                                           reconcile=_covers_everything(coverage))
        except Exception as exc:
            self.store.set_state("last_error", {"at": self.clock(), "error": f"scan feed publish failed: {exc}"[:500]})
            print(f"[deal-worker] scan feed publish error: {exc}")
            return {"error": str(exc)[:300]}

    def _sleep_for(self, coverage):
        if coverage["status"] == "skipped":
            return self.interval_s * 5
        ratio = coverage.get("api_calls", 0) / max(1, coverage.get("api_limit", 1))
        if ratio >= 0.90:
            return self.interval_s * 4
        if ratio >= 0.75:
            return self.interval_s * 2
        return self.interval_s

    # ------------------------------------------------------------ decisions
    def process_listings(self, listings):
        now = self.clock()
        try:
            tri = self.triage_fn()
        except Exception:
            tri = {"dismissed": {}, "bought": {}}
        best = {}
        for listing in listings:
            key = alerts.listing_key(listing)
            if key is None:
                continue
            decision = alerts.alert_decision(listing, now=now, triage_state=tri)
            held = best.get(key)
            # The same listing can appear under several searches. Keep the alerting, cheapest copy.
            if held is None or (decision["alert"], -(decision["delivered_cents"] or 0)) > \
                    (held[0]["alert"], -(held[0]["delivered_cents"] or 0)):
                best[key] = (decision, listing)

        eligible = [listing for decision, listing in best.values() if decision["alert"]]
        reasons = self.inventory_fn(eligible) if eligible else {}
        names = [c.name for c in self.channels]
        out = Counter()
        for key, (decision, listing) in best.items():
            payload = dict(listing)
            payload["_inv_reasons"] = reasons.get(key, [])
            if decision["alert"] and self.build_only and decision["kind"] == "fixed" and not payload["_inv_reasons"]:
                decision = {**decision, "alert": False, "reason": "build-only mode: no inventory match"}
            out["eligible"] += int(decision["alert"])
            res = self.store.record_decision(decision, payload, names, now)
            out["queued"] += len(res["queued"])
            out["suppressed"] += len(res["suppressed"])
        return {"listings": len(best), "eligible": out["eligible"], "queued": out["queued"],
                "suppressed": out["suppressed"]}

    # ------------------------------------------------------------- delivery
    def deliver_due(self, max_sends=None):
        limit = max_sends or self.max_sends
        by_name = {c.name: c for c in self.channels}
        sent = Counter()
        result = Counter()
        try:
            tri = self.triage_fn()
        except Exception:
            tri = None
        while True:
            open_channels = [n for n in by_name if sent[n] < limit]
            note = self.store.claim_next(self.worker_id, open_channels, self.clock(), CLAIM_TTL_S)
            if note is None:
                break
            outcome = self._deliver_one(note, by_name[note["channel"]], tri)
            result[outcome] += 1
            if outcome == "sent":
                result[("sent", note["channel"])] += 1
            sent[note["channel"]] += 1   # every claim spends the per-cycle channel budget
        return {"sent": result["sent"], "retry": result["retry"] + result["deferred"],
                "failed": result["failed"], "cancelled": result["cancelled"],
                "sent_by_channel": {n: result[("sent", n)] for n in by_name}}

    def _deliver_one(self, note, channel, tri):
        listing = dict(note["payload"])
        reasons = listing.pop("_inv_reasons", [])
        now = self.clock()

        def finish(outcome, **kw):
            self.store.complete(note["id"], self.worker_id, outcome, self.clock(), **kw)
            return outcome

        if note["expires_at"] is not None and note["expires_at"] <= now:
            return finish("cancelled", note="decision expired before delivery")
        try:
            fresh = self.revalidate(listing, note["kind"])
        except ListingGone as exc:
            return finish("cancelled", note=f"revalidation: {exc}")
        except RevalidationDeferred as exc:
            return finish("deferred", error=str(exc), retry_at=now + RETRY_BASE_S)
        except Exception as exc:
            return self._retry_or_fail(note, f"revalidation error: {exc}", None, finish)

        decision = alerts.alert_decision(fresh, now=self.clock(), triage_state=tri)
        if not decision["alert"]:
            return finish("cancelled", note=f"no longer eligible at send time: {decision['reason']}")
        try:
            channel.send(fresh, reasons)
        except DeliveryError as exc:
            if not exc.transient:
                return finish("failed", error=str(exc))
            return self._retry_or_fail(note, str(exc), exc.retry_after, finish)
        except Exception as exc:
            return self._retry_or_fail(note, f"unexpected send error: {exc}", None, finish)
        payload = {**fresh, "_inv_reasons": reasons}
        return finish("sent", payload=payload, delivered_cents=decision["delivered_cents"])

    def _retry_or_fail(self, note, error, retry_after, finish):
        if note["attempts"] >= MAX_ATTEMPTS:
            return finish("failed", error=f"gave up after {note['attempts']} attempts: {error}")
        delay = min(RETRY_MAX_S, RETRY_BASE_S * (2 ** max(0, note["attempts"] - 1)))
        if retry_after:
            delay = max(delay, float(retry_after))
        return finish("retry", error=error, retry_at=self.clock() + delay)

    # ---------------------------------------------------------------- loop
    def run_forever(self, stop_event=None):
        stop_event = stop_event or threading.Event()
        try:
            while not stop_event.is_set():
                sleep_for = self.interval_s
                try:
                    summary = self.run_cycle()
                    sleep_for = summary["next_sleep_s"]
                except Exception as exc:
                    self.store.set_state("last_error", {"at": self.clock(), "error": str(exc)[:500]})
                    print(f"[deal-worker] cycle error: {exc}")
                stop_event.wait(sleep_for)
        finally:
            self.store.release_lease(SCAN_LEASE, self.worker_id)


# ------------------------------------------------------------------ health
def health(store=None, now=None, db_path=None):
    """JSON-safe health dict. Never raises. Does not create the database."""
    now = time.time() if now is None else float(now)
    base = {"status": "unknown", "issues": [], "checked_at": _iso(now), "worker_id": None,
            "heartbeat_at": None, "heartbeat_age_s": None, "last_success_at": None, "last_scan": None,
            "partial_coverage": False, "coverage_message": "", "oldest_unprocessed_at": None,
            "oldest_unprocessed_age_s": None, "queue": {"by_channel": {}, "uncertain_deliveries": 0,
                                                         "failed_last_24h": 0},
            "last_delivery_failure": None, "last_error": None, "channels": [], "scan_lease_owner": None}
    try:
        if store is None:
            path = db_path or DEFAULT_DB
            if not os.path.exists(path):
                base.update(status="never_ran", issues=["The monitoring worker has never run."])
                return base
            store = AlertStore(path)
        hb = store.get_state("heartbeat")
        last_scan = store.get_state("last_scan")
        last_ok = store.get_state("last_successful_scan")
        failure = store.get_state("last_delivery_failure")
        last_error = store.get_state("last_error")
        queue = store.queue_summary(now)
        lease = store.lease_holder(SCAN_LEASE) or {}
        issues = []

        hb = hb or {}
        interval = float(hb.get("interval_s") or _interval_s())
        stale_after = max(3 * interval, 600)
        status = "ok"
        if hb.get("at") is None:
            status = "never_ran"
            issues.append("The monitoring worker has never run.")
        else:
            hb_age = now - float(hb["at"])
            base.update(worker_id=hb.get("worker_id"), heartbeat_at=_iso(hb["at"]),
                        heartbeat_age_s=int(hb_age), channels=list(hb.get("channels") or []))
            if hb_age > stale_after:
                status = "stale"
                issues.append(f"No heartbeat for {int(hb_age // 60)} minutes. The worker may have stopped.")
            if not base["channels"]:
                issues.append("No alert channels are configured.")

        if last_ok:
            base["last_success_at"] = _iso(last_ok.get("at"))
        if last_scan:
            base["last_scan"] = {
                "status": last_scan.get("status"), "mode": last_scan.get("mode"),
                "started_at": _iso(last_scan.get("started_at")), "finished_at": _iso(last_scan.get("finished_at")),
                "listings": int(last_scan.get("listings") or 0), "auctions": int(last_scan.get("auctions") or 0),
                "errors": [str(e)[:300] for e in (last_scan.get("errors") or [])][:10],
                "message": str(last_scan.get("message") or ""),
            }
            if last_scan.get("status") in ("partial", "failed", "skipped"):
                base["partial_coverage"] = True
                base["coverage_message"] = str(last_scan.get("message") or f"Last scan {last_scan.get('status')}.")
                issues.append(base["coverage_message"])
        if hb.get("at") is not None and (last_ok is None or now - float(last_ok.get("at") or 0) > stale_after):
            issues.append("No complete scan recently.")
            if status == "ok":
                status = "degraded"

        oldest = queue["oldest_unprocessed_at"]
        base["oldest_unprocessed_at"] = _iso(oldest)
        base["oldest_unprocessed_age_s"] = int(now - oldest) if oldest is not None else None
        base["queue"] = {"by_channel": queue["by_channel"], "uncertain_deliveries": queue["uncertain_deliveries"],
                         "failed_last_24h": queue["failed_last_24h"]}
        if oldest is not None and now - oldest > stale_after:
            issues.append(f"Notifications have waited {int((now - oldest) // 60)} minutes.")
            if status == "ok":
                status = "degraded"
        if failure:
            base["last_delivery_failure"] = {
                "at": _iso(failure.get("at")), "channel": failure.get("channel"),
                "listing_key": failure.get("listing_key"), "error": str(failure.get("error") or ""),
                "final": bool(failure.get("final")), "attempts": int(failure.get("attempts") or 0)}
        if queue["failed_last_24h"]:
            issues.append(f"{queue['failed_last_24h']} notification(s) failed permanently in the last 24 hours.")
            if status == "ok":
                status = "degraded"
        if base["partial_coverage"] and status == "ok":
            status = "degraded"
        if last_error:
            base["last_error"] = {"at": _iso(last_error.get("at")), "error": str(last_error.get("error") or "")}
        base["scan_lease_owner"] = lease.get("owner") if (lease.get("expires_at") or 0) > now else None
        base.update(status=status, issues=issues)
        return base
    except Exception as exc:
        base.update(status="unknown", issues=[f"Health check failed: {str(exc)[:300]}"])
        return base


# -------------------------------------------------------------------- CLI
def main(argv=None):
    load_dotenv()
    ap = argparse.ArgumentParser(description="Standalone deal monitoring worker.")
    ap.add_argument("--once", action="store_true", help="Run one cycle and exit.")
    ap.add_argument("--dry-run", action="store_true", help="Print alerts instead of sending them.")
    ap.add_argument("--health", action="store_true", help="Print health JSON and exit.")
    ap.add_argument("--db", default=None, help=f"SQLite path (default {DEFAULT_DB}).")
    args = ap.parse_args(argv)

    if args.health:
        print(json.dumps(health(db_path=args.db), indent=2))
        return 0
    channels = [LogChannel()] if args.dry_run else None
    worker = DealWorker(store=AlertStore(args.db) if args.db else None, channels=channels)
    if not worker.channels:
        print("[deal-worker] No channels configured. Decisions are stored, nothing is sent.")
    if args.once:
        summary = worker.run_cycle()
        print(json.dumps(summary, indent=2, default=str))
        worker.store.release_lease(SCAN_LEASE, worker.worker_id)
        return 0
    print(f"[deal-worker] {worker.worker_id} started. Interval {worker.interval_s}s.")
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
