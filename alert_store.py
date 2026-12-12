"""
Durable SQLite store for the deal monitoring worker.

Holds the latest alert decision per listing, one notification row per
(listing, revision, channel), the last successful delivery per channel,
a per-attempt outcome log, a single-scanner lease and worker state
(heartbeat, scan coverage, last failure).

It also holds the scan feed: the latest scanned row per listing, shared with
the web app so /api/deals and /api/assembly show what the worker found.

Every write that must agree with another write happens in one
BEGIN IMMEDIATE transaction, so two worker processes on the same machine
cannot both claim one notification.
"""

from datetime import datetime, timezone
import json
import os
import sqlite3

DEFAULT_DB = os.environ.get("DEAL_WORKER_DB") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "monitoring.db")

# A repeat alert for a listing a channel already delivered needs the delivered
# cost to fall by at least this percent, or the listing must lapse and requalify.
REPEAT_DROP_PCT = 5
# A listing that an explicit ineligible decision lapsed, and that requalified at the same price
# may alert again only after this long since the last delivery.
REQUALIFY_COOLDOWN_S = 24 * 3600
# Scan feed rows that are not unexpired deals are kept this long after they were last observed,
# so diagnostics can count recent rejections and expiries. Unexpired deals stay until they expire.
FEED_RETAIN_S = 6 * 3600
FEED_STATE_KEY = "scan_feed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    listing_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    revision TEXT NOT NULL,
    eligible INTEGER NOT NULL,
    reason TEXT,
    delivered_cents INTEGER,
    market_cents INTEGER,
    expires_at REAL,
    observed_at REAL NOT NULL,
    lapsed_at REAL,
    listing_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_key TEXT NOT NULL,
    revision TEXT NOT NULL,
    channel TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    claimed_by TEXT,
    claim_expires_at REAL,
    delivered_cents INTEGER,
    expires_at REAL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    sent_at REAL,
    last_error TEXT,
    note TEXT,
    uncertain INTEGER NOT NULL DEFAULT 0,
    UNIQUE (listing_key, revision, channel)
);
CREATE INDEX IF NOT EXISTS notifications_due ON notifications (status, next_attempt_at);
CREATE TABLE IF NOT EXISTS deliveries (
    listing_key TEXT NOT NULL,
    channel TEXT NOT NULL,
    revision TEXT NOT NULL,
    delivered_cents INTEGER,
    sent_at REAL NOT NULL,
    PRIMARY KEY (listing_key, channel)
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    notification_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    at REAL NOT NULL,
    outcome TEXT NOT NULL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS leases (
    name TEXT PRIMARY KEY,
    owner TEXT,
    expires_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scan_feed (
    listing_key TEXT PRIMARY KEY,
    observed_at REAL NOT NULL,
    mode TEXT NOT NULL,
    expires_at REAL,
    ends_at REAL,
    listing_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class AlertStore:
    def __init__(self, path=None):
        self.path = path or DEFAULT_DB
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA journal_mode = WAL")
        return _Conn(conn)

    # ------------------------------------------------------------------ state
    def set_state(self, key, value):
        with self._connect() as conn:
            conn.execute("INSERT INTO state (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, json.dumps(value)))

    def get_state(self, key, default=None):
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    # ------------------------------------------------------------------ lease
    def acquire_lease(self, name, owner, now, ttl_s):
        """Take or renew a named lease. True when `owner` holds it until now + ttl_s."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT OR IGNORE INTO leases (name, owner, expires_at) VALUES (?, NULL, 0)", (name,))
            cur = conn.execute(
                "UPDATE leases SET owner = ?, expires_at = ? "
                "WHERE name = ? AND (owner = ? OR owner IS NULL OR expires_at < ?)",
                (owner, now + ttl_s, name, owner, now))
            conn.execute("COMMIT")
            return cur.rowcount == 1

    def release_lease(self, name, owner):
        with self._connect() as conn:
            conn.execute("UPDATE leases SET owner = NULL, expires_at = 0 WHERE name = ? AND owner = ?",
                         (name, owner))

    def lease_holder(self, name):
        with self._connect() as conn:
            row = conn.execute("SELECT owner, expires_at FROM leases WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    # -------------------------------------------------------------- decisions
    def record_decision(self, decision, listing, channels, now):
        """Store the latest decision for a listing and, when it alerts, queue one
        notification per channel in the same transaction.

        `decision` is alerts.alert_decision() output. Returns
        {"queued": [channel...], "suppressed": [channel...], "refreshed": [channel...]}.
        """
        key = decision["listing_key"]
        out = {"queued": [], "suppressed": [], "refreshed": []}
        listing_json = json.dumps(listing, default=str)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            prev = conn.execute("SELECT * FROM decisions WHERE listing_key = ?", (key,)).fetchone()
            eligible = bool(decision["alert"])
            lapsed_at = prev["lapsed_at"] if prev else None
            if prev and prev["eligible"] and not eligible:
                lapsed_at = now
            conn.execute(
                "INSERT INTO decisions (listing_key, kind, revision, eligible, reason, delivered_cents, market_cents, "
                "expires_at, observed_at, lapsed_at, listing_json) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(listing_key) DO UPDATE SET kind=excluded.kind, revision=excluded.revision, "
                "eligible=excluded.eligible, reason=excluded.reason, delivered_cents=excluded.delivered_cents, "
                "market_cents=excluded.market_cents, expires_at=excluded.expires_at, observed_at=excluded.observed_at, "
                "lapsed_at=excluded.lapsed_at, listing_json=excluded.listing_json",
                (key, decision["kind"], decision["revision"], int(eligible), decision.get("reason"),
                 decision.get("delivered_cents"), decision.get("market_cents"), decision.get("expires_at"),
                 now, lapsed_at, listing_json))

            # A listing that lapsed and requalified is a new event, so it gets a new revision.
            revision = decision["revision"] + (f":q{int(lapsed_at)}" if lapsed_at else "")
            if not eligible:
                conn.execute(
                    "UPDATE notifications SET status = 'cancelled', note = ?, updated_at = ? "
                    "WHERE listing_key = ? AND status = 'pending'",
                    ("no longer eligible: " + str(decision.get("reason") or ""), now, key))
                conn.execute("COMMIT")
                return out

            for channel in channels:
                active = conn.execute(
                    "SELECT id, status FROM notifications WHERE listing_key = ? AND channel = ? "
                    "AND status IN ('pending', 'sending')", (key, channel)).fetchone()
                if active is not None:
                    if active["status"] == "pending":
                        # Keep one queued message per listing and channel. Refresh it with the newest data.
                        conn.execute(
                            "UPDATE notifications SET payload_json = ?, delivered_cents = ?, expires_at = ?, "
                            "revision = ?, updated_at = ? WHERE id = ? AND NOT EXISTS ("
                            "SELECT 1 FROM notifications n2 WHERE n2.listing_key = ? AND n2.channel = ? "
                            "AND n2.revision = ? AND n2.id != ?)",
                            (listing_json, decision.get("delivered_cents"), decision.get("expires_at"),
                             revision, now, active["id"], key, channel, revision, active["id"]))
                        out["refreshed"].append(channel)
                    else:
                        out["suppressed"].append(channel)
                    continue
                last = conn.execute("SELECT * FROM deliveries WHERE listing_key = ? AND channel = ?",
                                    (key, channel)).fetchone()
                if last is not None and not _repeat_allowed(last, decision, lapsed_at, now):
                    out["suppressed"].append(channel)
                    continue
                # A cancelled row (expired, sold-then-relisted, briefly ineligible) can be revived by a fresh
                # qualifying decision. Sent and failed rows for the same revision stay final.
                cur = conn.execute(
                    "INSERT INTO notifications (listing_key, revision, channel, kind, status, attempts, "
                    "next_attempt_at, delivered_cents, expires_at, payload_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(listing_key, revision, channel) DO UPDATE SET status = 'pending', attempts = 0, "
                    "next_attempt_at = excluded.next_attempt_at, delivered_cents = excluded.delivered_cents, "
                    "expires_at = excluded.expires_at, payload_json = excluded.payload_json, "
                    "created_at = excluded.created_at, updated_at = excluded.updated_at, last_error = NULL, "
                    "note = 'requeued after cancellation', uncertain = 0 "
                    "WHERE notifications.status = 'cancelled'",
                    (key, revision, channel, decision["kind"], now, decision.get("delivered_cents"),
                     decision.get("expires_at"), listing_json, now, now))
                (out["queued"] if cur.rowcount == 1 else out["suppressed"]).append(channel)
            conn.execute("COMMIT")
        return out

    def expire(self, now):
        """Cancel queued notifications whose decision expired. Returns the count."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE notifications SET status = 'cancelled', note = 'decision expired', updated_at = ? "
                "WHERE status = 'pending' AND expires_at IS NOT NULL AND expires_at <= ?", (now, now))
            # Routine TTL expiry is not a lapse. Only an explicit ineligible decision counts as one,
            # so an unchanged listing is not re-announced every cooldown period.
            conn.execute(
                "UPDATE decisions SET eligible = 0, reason = 'expired' "
                "WHERE eligible = 1 AND expires_at IS NOT NULL AND expires_at <= ?", (now,))
            conn.execute("COMMIT")
            return cur.rowcount

    # -------------------------------------------------------------- scan feed
    def publish_scan(self, entries, observed_at, meta, reconcile=False, retain_s=FEED_RETAIN_S):
        """Publish one scan's rows to the shared scan feed in one transaction.

        entries: [(listing_key, listing)]. Each row replaces the stored row for its key only when it
        was observed at the same time or later, so an older scan that finishes late cannot undo a
        newer rejection. reconcile=True (a complete full scan) removes fixed price rows this scan did
        not see and that were observed before it. Rows whose listing ended are removed, and rows that
        are not unexpired deals are removed `retain_s` after they were last observed.
        meta (mode, status, errors, coverage reports, ...) replaces the stored scan meta only when
        this scan started at or after the stored one. Returns {"written", "removed"}.
        """
        rows = {}
        for key, listing in entries:
            if not key:
                continue
            held = rows.get(key)
            if held is None or _feed_rank(listing) > _feed_rank(held):
                rows[key] = listing
        mode = str(meta.get("mode") or "")
        written = 0
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for key, listing in rows.items():
                cur = conn.execute(
                    "INSERT INTO scan_feed (listing_key, observed_at, mode, expires_at, ends_at, listing_json) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(listing_key) DO UPDATE SET observed_at=excluded.observed_at, "
                    "mode=excluded.mode, expires_at=excluded.expires_at, ends_at=excluded.ends_at, "
                    "listing_json=excluded.listing_json WHERE excluded.observed_at >= scan_feed.observed_at",
                    (key, observed_at, mode, _ts((listing.get("deal_decision") or {}).get("expires_at")),
                     _ts(listing.get("end_date")), json.dumps(listing, default=str)))
                written += cur.rowcount
            removed = 0
            if reconcile:
                removed += conn.execute(
                    "DELETE FROM scan_feed WHERE observed_at < ? AND json_extract(listing_json, '$.buying_option') "
                    "IS NOT 'AUCTION'", (observed_at,)).rowcount
            now = max(observed_at, float(meta.get("finished_at") or observed_at))
            removed += _prune_feed(conn, now, retain_s)
            prev = conn.execute("SELECT value FROM state WHERE key = ?", (FEED_STATE_KEY,)).fetchone()
            prev_started = None
            if prev is not None:
                try:
                    prev_started = json.loads(prev["value"]).get("started_at")
                except (ValueError, AttributeError):
                    prev_started = None
            if prev_started is None or observed_at >= float(prev_started):
                conn.execute("INSERT INTO state (key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (FEED_STATE_KEY, json.dumps({**meta, "started_at": observed_at}, default=str)))
            conn.execute("COMMIT")
        return {"written": written, "removed": removed}

    def scan_feed(self, now):
        return _read_feed(self._connect, now)

    def decision(self, listing_key):
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM decisions WHERE listing_key = ?", (listing_key,)).fetchone()
        return dict(row) if row else None

    # ----------------------------------------------------------- notifications
    def claim_next(self, worker_id, channels, now, claim_ttl_s=300):
        """Atomically claim the next due notification for one of `channels`.

        A `sending` row whose claim expired (its worker died mid-send) goes back
        to `pending` with uncertain = 1, because the provider may have accepted it.
        """
        if not channels:
            return None
        marks = ",".join("?" for _ in channels)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE notifications SET status = 'pending', claimed_by = NULL, uncertain = 1, "
                "note = 'claim expired before an outcome was recorded; a repeat is possible', updated_at = ? "
                "WHERE status = 'sending' AND claim_expires_at < ?", (now, now))
            row = conn.execute(
                f"SELECT id FROM notifications WHERE status = 'pending' AND next_attempt_at <= ? "
                f"AND channel IN ({marks}) ORDER BY next_attempt_at, id LIMIT 1",
                (now, *channels)).fetchone()
            if row is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE notifications SET status = 'sending', claimed_by = ?, claim_expires_at = ?, "
                "attempts = attempts + 1, updated_at = ? WHERE id = ? AND status = 'pending'",
                (worker_id, now + claim_ttl_s, now, row["id"]))
            claimed = conn.execute("SELECT * FROM notifications WHERE id = ?", (row["id"],)).fetchone()
            conn.execute("COMMIT")
        return _notification(claimed)

    def complete(self, notification_id, worker_id, outcome, now, error=None, retry_at=None, note=None,
                 payload=None, delivered_cents=None):
        """Record a claimed notification's outcome.

        outcome: sent | retry | deferred | failed | cancelled. `deferred` returns the
        row to the queue without spending an attempt (quota or revalidation outage).
        Returns False when this worker no longer holds the claim.
        """
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (notification_id,)).fetchone()
            if row is None or row["status"] != "sending" or row["claimed_by"] != worker_id:
                conn.execute("COMMIT")
                return False
            fields = {"claimed_by": None, "claim_expires_at": None, "updated_at": now}
            if note is not None:
                fields["note"] = note
            if payload is not None:
                fields["payload_json"] = json.dumps(payload, default=str)
            if delivered_cents is not None:
                fields["delivered_cents"] = delivered_cents
            if outcome == "sent":
                fields.update(status="sent", sent_at=now, last_error=None)
                cents = delivered_cents if delivered_cents is not None else row["delivered_cents"]
                conn.execute(
                    "INSERT INTO deliveries (listing_key, channel, revision, delivered_cents, sent_at) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(listing_key, channel) DO UPDATE SET "
                    "revision = excluded.revision, delivered_cents = excluded.delivered_cents, sent_at = excluded.sent_at",
                    (row["listing_key"], row["channel"], row["revision"], cents, now))
            elif outcome in ("retry", "deferred"):
                fields.update(status="pending", next_attempt_at=retry_at if retry_at is not None else now,
                              last_error=error)
                if outcome == "deferred":
                    fields["attempts"] = max(0, row["attempts"] - 1)
            elif outcome in ("failed", "cancelled"):
                fields.update(status=outcome, last_error=error)
            else:
                conn.execute("ROLLBACK")
                raise ValueError(f"unknown outcome {outcome!r}")
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE notifications SET {sets} WHERE id = ?", (*fields.values(), notification_id))
            conn.execute("INSERT INTO attempts (notification_id, channel, at, outcome, error) VALUES (?, ?, ?, ?, ?)",
                         (notification_id, row["channel"], now, outcome, error or note))
            if outcome in ("failed", "retry"):
                failure = {"at": now, "channel": row["channel"], "listing_key": row["listing_key"],
                           "error": (error or "")[:500], "final": outcome == "failed",
                           "attempts": row["attempts"]}
                conn.execute("INSERT INTO state (key, value) VALUES ('last_delivery_failure', ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(failure),))
            conn.execute("COMMIT")
            return True

    def notifications(self, listing_key=None, status=None):
        sql, args = "SELECT * FROM notifications WHERE 1 = 1", []
        if listing_key is not None:
            sql += " AND listing_key = ?"
            args.append(listing_key)
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY id", args).fetchall()
        return [_notification(r) for r in rows]

    def attempts(self, notification_id=None):
        with self._connect() as conn:
            if notification_id is None:
                rows = conn.execute("SELECT * FROM attempts ORDER BY id").fetchall()
            else:
                rows = conn.execute("SELECT * FROM attempts WHERE notification_id = ? ORDER BY id",
                                    (notification_id,)).fetchall()
        return [dict(r) for r in rows]

    def queue_summary(self, now):
        with self._connect() as conn:
            counts = {}
            for row in conn.execute("SELECT channel, status, COUNT(*) AS n FROM notifications GROUP BY channel, status"):
                counts.setdefault(row["channel"], {})[row["status"]] = row["n"]
            oldest = conn.execute(
                "SELECT MIN(created_at) AS t FROM notifications WHERE status IN ('pending', 'sending')").fetchone()["t"]
            uncertain = conn.execute(
                "SELECT COUNT(*) AS n FROM notifications WHERE uncertain = 1").fetchone()["n"]
            failed_day = conn.execute(
                "SELECT COUNT(*) AS n FROM notifications WHERE status = 'failed' AND updated_at >= ?",
                (now - 86400,)).fetchone()["n"]
        return {"by_channel": counts, "oldest_unprocessed_at": oldest,
                "uncertain_deliveries": uncertain, "failed_last_24h": failed_day}


def _repeat_allowed(last, decision, lapsed_at, now):
    new_cents = decision.get("delivered_cents")
    old_cents = last["delivered_cents"]
    if new_cents is not None and old_cents is not None and 100 * new_cents <= (100 - REPEAT_DROP_PCT) * old_cents:
        return True
    requalified = lapsed_at is not None and lapsed_at > last["sent_at"]
    return requalified and now - last["sent_at"] >= REQUALIFY_COOLDOWN_S


def _ts(value):
    """Unix seconds from an ISO 8601 string (naive read as UTC) or a number. None when unreadable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _feed_rank(listing):
    """Among copies of one listing in one scan, prefer an eligible decision, then the cheaper one."""
    decision = listing.get("deal_decision") or {}
    cents = decision.get("delivered_cents")
    cents = cents if isinstance(cents, (int, float)) and not isinstance(cents, bool) else float("inf")
    return (decision.get("eligible") is True, -cents)


def _prune_feed(conn, now, retain_s):
    return conn.execute(
        "DELETE FROM scan_feed WHERE (ends_at IS NOT NULL AND ends_at <= ?) OR "
        "(observed_at < ? AND NOT (expires_at IS NOT NULL AND expires_at > ? AND "
        "json_extract(listing_json, '$.deal_decision.eligible') IS 1))",
        (now, now - retain_s, now)).rowcount


def _read_feed(connect, now):
    with connect() as conn:
        rows = conn.execute(
            "SELECT listing_key, observed_at, mode, listing_json FROM scan_feed "
            "WHERE ends_at IS NULL OR ends_at > ? ORDER BY observed_at DESC, listing_key", (now,)).fetchall()
        meta = conn.execute("SELECT value FROM state WHERE key = ?", (FEED_STATE_KEY,)).fetchone()
    listings = []
    for row in rows:
        try:
            listing = json.loads(row["listing_json"])
        except ValueError:
            continue
        if isinstance(listing, dict):
            listing["feed_observed_at"] = row["observed_at"]
            listing["feed_mode"] = row["mode"]
            listings.append(listing)
    try:
        meta = json.loads(meta["value"]) if meta is not None else None
    except ValueError:
        meta = None
    return {"listings": listings, "meta": meta if isinstance(meta, dict) else None}


def read_scan_feed(path, now):
    """The shared scan feed for readers such as the web app: {"listings", "meta"}, or None when the
    database or its feed table does not exist yet. Never creates the database or its tables."""
    if not path or not os.path.exists(path):
        return None

    def connect():
        conn = sqlite3.connect(path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return _Conn(conn)

    try:
        return _read_feed(connect, now)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return None
        raise


def _notification(row):
    if row is None:
        return None
    out = dict(row)
    try:
        out["payload"] = json.loads(out.pop("payload_json"))
    except ValueError:
        out["payload"] = {}
    return out


class _Conn:
    """Closes the connection on exit and rolls back an open transaction after an error."""

    def __init__(self, conn):
        self.conn = conn

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
        finally:
            self.conn.close()
        return False
