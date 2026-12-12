# Monitoring worker and alert delivery

Deal monitoring runs in its own process, `deal_worker.py`. The web server (`app.py`, `serve_remote.py`) no longer polls eBay or sends alerts. If the worker stops, the web UI keeps working, and `alerts.worker_health()` reports the stop.

## What alerts

A fixed price listing alerts only when the scanner set `listing["deal_decision"]` and `alerts.validate_deal_decision()` accepts it:

| Field | Requirement |
| --- | --- |
| `eligible` | Exactly `True` |
| `expires_at` | ISO 8601 with a UTC offset, later than now |
| `market_cents` | Integer above 0 |
| `delivered_cents` | Integer, 0 or more, below `market_cents` |
| `discount_pct` | Finite number, shown rounded down |
| `sample_count` | Integer |
| `condition_evidence` | At least one working-condition excerpt. Accepts the `deal_decision.condition_evidence()` dict, a list of excerpts or a string. |

No profit floor, part spread, confidence level or local flip estimate can admit a listing that the decision rejected. A listing with no `deal_decision` never alerts. Triage dismissals and purchases still hide listings.

Auctions (`buying_option == "AUCTION"`) keep their own gate. The auction must close within `config.AUCTION_ALERT_MINUTES`. It needs a reliable hardware match and bid headroom of at least `config.AUCTION_MIN_HEADROOM` under the local flip `max_auction_bid`. A `deal_decision` on an auction is ignored.

Optional `deal_decision` fields that appear in messages: `variant`, `max_delivered_cents` (shown as "Limit"), `market.age_days`, `market.snapshot_id`, `cost.assumptions`, `condition_evidence.note`, `variation_id` (part of the listing key) and `listing_revision`.

## How a cycle works

Each cycle, by default every `config.ALERT_POLL_MINUTES`, does the following:

1. Writes a heartbeat.
2. Takes the `scanner` lease in SQLite. While another worker holds it, this worker only delivers.
3. Reads eBay API usage. When the daily budget is spent, it skips the scan, records `skipped` coverage and sleeps five intervals. Above 75% and 90% of the budget, it sleeps two and four intervals.
4. Runs `scanner.scan_all()` when no complete scan finished in the last `max(15 min, 5 intervals)`. This covers the first run and any missed window. Otherwise it runs `scanner.scan_fast_lane()`. Ending-soon auctions are scanned every `config.AUCTION_POLL_EVERY_N` cycles.
5. Publishes the scan to the shared scan feed (see below). A publish failure is recorded in `last_error` and the cycle continues.
6. Stores each listing's decision. When a listing alerts, the same transaction queues one notification per channel. Duplicates of a listing across searches collapse to one.
7. Cancels queued notifications whose decision expired.
8. Claims due notifications one at a time and revalidates each listing. If it still qualifies, the worker sends it and records the outcome for that channel. Each channel sends at most `config.ALERT_MAX_PER_RUN` per cycle.

Search errors mark the scan `partial`. A scan exception marks it `failed`. Delivery still runs in both cases.

## Shared scan feed

The worker's scans reach the web app through the `scan_feed` table and the `scan_feed` state row in the same SQLite database. `/api/deals`, `/api/assembly` and every other caller of `app.get_cached_only()` or `app.cached_scan()` merge it with the web scan cache at read time. The merge never writes to the web cache or to the worker database.

Worker rules (`AlertStore.publish_scan`):

- One row per listing key (`alerts.listing_key`). Copies of one listing in one scan collapse to the eligible, cheapest copy.
- A row's observation time is the scan's start time. A row replaces the stored row only when it is at least as new, so an older scan that finishes late cannot undo a newer rejection or price change.
- A fast lane or partial scan only adds and replaces rows. Unexpired deals it did not see stay.
- A full scan with no errors, whose every search report says `complete`, removes fixed price rows it did not see. Auction rows are not covered by full scans and stay until they end.
- Rows whose listing `end_date` has passed are removed and never read. Rows that are not unexpired eligible deals (rejected, expired, undecided) are removed `alert_store.FEED_RETAIN_S` (6 hours) after they were last observed. Until then they count in the feed diagnostics.
- The scan meta (mode, status, errors, per-search coverage reports) is replaced only by a scan that started at or after the stored one. A budget-skipped cycle publishes nothing.

Web app rules (`app.merge_worker_feed`):

- For each listing the newer observation wins. A web row's time is its `seen_at` (fast lane merges) or the web scan time. Ties go to the web row.
- A complete web scan drops worker-only rows observed before it.
- When the worker's last scan is newer than the web scan, its errors (prefixed `Monitoring worker:`) and its search reports (tagged `"source": "deal_worker"`) join the response. A newer partial worker scan can therefore show `scan_incomplete`.
- `scanned_at` is the newest of the web scan, the worker scan and any worker row.
- Eligibility is still decided per request by `app.classify_listing`, so expired decisions and rows from another decision version never show as deals.
- The web app reads `DEAL_WORKER_DB` (default `data/monitoring.db`) only when it already exists and only under the same conditions as the disk scan cache: not in `app.testing`, not with `DISABLE_DISK_SCAN_CACHE` or `DISABLE_WORKER_FEED`, and only against the real eBay API. Tests set `app.WORKER_FEED_DB` to a temporary path. A missing table, a locked database or a corrupt file falls back to the web cache alone.

Both sides survive restarts. The feed lives in SQLite, and the worker creates the table on start in databases from earlier versions.

## Delivery guarantees

- **One claim per notification.** Claims use `BEGIN IMMEDIATE`, so two workers on one machine cannot send the same row.
- **Per-channel outcomes.** Each `(listing, revision, channel)` is its own row. A failing email channel does not cause Discord to resend.
- **Retries.** Transient errors (timeouts, 5xx, 429, SMTP disconnects) retry after 60 s, 120 s, 240 s, and so on, up to 1 hour. A Discord `Retry-After` value extends the wait. After 6 attempts the row is `failed`. Permanent errors (Discord 4xx, SMTP auth or recipient refusal) fail at once.
- **Revalidation before every attempt.** By default, if `scanner.revalidate_listing(listing)` exists, the worker calls it and uses the returned listing with a fresh `deal_decision`, or `None` when the listing is gone. Otherwise it calls `ebay_api.get_item` and keeps the stored decision only if price and shipping are unchanged. A sold, ended, changed or unverifiable listing cancels the notification. A quota or network problem defers it without spending an attempt.
- **Repeat suppression.** After a channel delivers a listing, a new alert needs one of two things. Either the delivered cost falls at least 5% below the delivered price (`alert_store.REPEAT_DROP_PCT`), or the scanner explicitly marks the listing ineligible, it requalifies, and 24 hours have passed since the last delivery. Routine decision expiry does not count as a lapse.
- **Crash recovery.** A claim lasts 5 minutes. A row left in `sending` by a dead worker returns to the queue with `uncertain = 1`.
- **Known duplicate risk.** A provider can accept a message and then time out before replying. The retry then sends it again. Health reports `uncertain_deliveries`.

## Setup

Channels come from `.env`:

| Variable | Effect |
| --- | --- |
| `ALERT_EMAIL_USER`, `ALERT_EMAIL_APP_PASSWORD`, `ALERT_EMAIL_TO` | Email channel. `SMTP_HOST` and `SMTP_PORT` default to Gmail SSL. |
| `DISCORD_WEBHOOK_URL` | Discord channel |
| `ALERT_DRY_RUN=1` | Replaces every channel with one that prints alerts and sends nothing |
| `ALERT_MODE=build_only` | Fixed price alerts only for listings with an inventory match |
| `DEAL_WORKER_DB` | SQLite path. Default `data/monitoring.db` |
| `DEAL_WORKER_IN_PROCESS=1` | Legacy: lets `alerts.start_background_poller()` run the worker in a web process thread. Off by default. |

Commands:

```
python deal_worker.py --dry-run --once   # one cycle, print alerts, send nothing
python deal_worker.py --once             # one cycle with real channels
python deal_worker.py                    # run until stopped
python deal_worker.py --health           # health JSON
```

`python alerts.py --once | --watch | --health` forwards to the same worker. `python alerts.py --test-email` sends one sample email directly and bypasses the queue.

Scanning still calls the eBay Browse API and counts against the daily budget, including in `--dry-run` mode.

### Keeping it running

Run exactly one supervised worker per machine. A second copy is safe but only delivers. Examples:

- **Windows Task Scheduler:** trigger "At log on" or "At startup". Action `python.exe deal_worker.py`, start in the repo folder. Enable "If the task fails, restart every 1 minute". Do not set a time limit.
- **systemd:** `ExecStart=/path/to/venv/bin/python deal_worker.py`, `WorkingDirectory=` the repo, `Restart=always`, `RestartSec=30`.

The database uses WAL mode. Keep it on a local disk, not a network share.

## Health

`alerts.worker_health()` returns a JSON-safe dict. It never raises and does not create the database.

```json
{
  "status": "ok | degraded | stale | never_ran | unknown",
  "issues": ["human-readable problems"],
  "checked_at": "2027-01-15T08:00:00Z",
  "worker_id": "host:pid:abc123",
  "heartbeat_at": "...Z", "heartbeat_age_s": 42,
  "last_success_at": "...Z",
  "last_scan": {"status": "complete | partial | failed | skipped", "mode": "fast_lane | full",
                "started_at": "...Z", "finished_at": "...Z", "listings": 120, "auctions": 8,
                "errors": [], "message": ""},
  "partial_coverage": false, "coverage_message": "",
  "oldest_unprocessed_at": null, "oldest_unprocessed_age_s": null,
  "queue": {"by_channel": {"email": {"sent": 3, "pending": 1}}, "uncertain_deliveries": 0, "failed_last_24h": 0},
  "last_delivery_failure": {"at": "...Z", "channel": "email", "listing_key": "123", "error": "...", "final": false, "attempts": 1},
  "last_error": null,
  "channels": ["email", "discord"],
  "scan_lease_owner": "host:pid:abc123"
}
```

- `stale`: no heartbeat for `max(3 × poll interval, 10 minutes)`. The worker has probably stopped.
- `degraded`: the last scan was partial, failed or skipped. Other causes are no complete scan recently, a notification waiting longer than the stale window, or a permanent failure in the last 24 hours.
- `never_ran`: no database or no heartbeat yet.

## Integration contract

- **Scanner:** set `deal_decision` on every fixed price listing, using the shape above. Optionally add `scanner.revalidate_listing(listing) -> listing | None` for a full re-decision before send.
- **Web app:** reads the shared scan feed as described above. Expose `alerts.worker_health()`, for example at `GET /api/monitoring/health`. Do not call `alerts.start_background_poller()`. `alerts.check_and_send_alerts(listings)` keeps its signature. It returns `configured`, `channels`, `candidates`, `queued`, `sent` and `failed`.
- **Inventory:** `inventory.suggest_purchases(items, listings, limit)` supplies the "Inventory match" reasons, keyed by `item_id`.

## Not yet covered

- Digest mode (one message for several alerts).
- Overlapping-window pagination and per-category API budgets live in `scanner`/`ebay_api`. The worker only reconciles by running a full scan after a gap.
- The web app does not count a recent worker scan as fresh. `/api/deals` without `cached=1` still runs its own scan once the web cache is older than `config.SCAN_CACHE_SECONDS`.
- Worker rows are not annotated with inventory matches until a request reads them, and the worker's own `scanner.scan_all` call does not reuse earlier rows (`previous_listings`), so each full scan fetches details again.
- An auction's current bid is not rechecked before send. Only its time window is rechecked.
- Outcomes after acceptance (timeout after a provider accepted the message) cannot be deduplicated. They are only flagged as uncertain.
