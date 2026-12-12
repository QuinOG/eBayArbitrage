import json
import math
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()  # reads .env into environment variables before anything uses them

import active_bin
import alerts
import config
import inventory
import triage
from deal_desk import analyze, listing_url
from ebay_api import get_item
from scanner import MANUAL_SEARCH, PART_NAMES, price_text, scan_all, score_listing

app = Flask(__name__)
SCAN_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "scan_cache.json")
SCAN_CACHE = {"at": 0.0, "result": None}
SCAN_LOCK = threading.Lock()  # Concurrent requests can share a scan.
WORKER_FEED_DB = None  # Tests point this at a temp database. None means alert_store.DEFAULT_DB when allowed.


def _disk_cache_enabled():
    # Keep unit tests (mocked scan_all) and the E2E fake server isolated from local disk cache.
    if app.testing or os.environ.get("DISABLE_DISK_SCAN_CACHE"):
        return False
    import ebay_api, scanner
    if scan_all is not scanner.scan_all:
        return False
    return "api.ebay.com" in ebay_api.BROWSE_URL


def _cache_signature():
    """Invalidate disk scan cache automatically whenever pricing/cap rules change."""
    import prices
    try:
        prices_mtime = round(os.path.getmtime(prices.PRICES_FILE), 2)
    except OSError:
        prices_mtime = 0.0
    return {
        "schema": 5,  # 5: rows carry deal_decision. Older caches cannot qualify deals.
        "deal_min_discount": getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10),
        "deal_version": current_decision_version(),
        "mobo_cap": config.MOBO_BUILD_CAP_ENABLED,
        "mobo_max": config.MOBO_MAX_BUILD_VALUE,
        "mobo_ratio": config.MOBO_CPU_RATIO_CAP,
        "mobo_floor": config.MOBO_MIN_WORKING_FLOOR,
        "bin_discount": config.ACTIVE_BIN_DISCOUNT,
        "min_local_flip": config.MIN_LOCAL_FLIP_PROFIT,
        "prices_mtime": prices_mtime,
        "price_reviews": len(config.PRICE_REVIEWS),
        "prices_csv_fallback": getattr(config, "ALLOW_PRICES_CSV_FALLBACK", False),
    }


def _load_disk_scan_cache():
    if not _disk_cache_enabled() or not os.path.exists(SCAN_CACHE_FILE):
        return None
    try:
        with open(SCAN_CACHE_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict) or not isinstance(raw.get("listings"), list):
            return None
        if raw.get("sig") != _cache_signature():
            return None
        return (raw["listings"], raw.get("errors") or [], raw.get("coverage") or []), float(raw.get("at") or 0.0)
    except (OSError, ValueError, TypeError):
        return None


def _save_disk_scan_cache(result, scanned_at):
    if not _disk_cache_enabled():
        return
    listings, errors, reports = result
    if errors:
        return
    try:
        os.makedirs(os.path.dirname(SCAN_CACHE_FILE), exist_ok=True)
        tmp = SCAN_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": scanned_at, "sig": _cache_signature(), "listings": listings, "errors": errors, "coverage": reports}, f)
        os.replace(tmp, SCAN_CACHE_FILE)
    except OSError:
        pass


def merge_into_scan_cache(new_listings, source="fast_lane"):
    """Merge freshly sniped fast-lane or auction listings into SCAN_CACHE so
    /scanner and /inventory immediately reflect background poller discoveries."""
    if not new_listings:
        return 0
    now = time.time()
    with SCAN_LOCK:
        if SCAN_CACHE["result"] is None:
            loaded = _load_disk_scan_cache()
            if loaded is not None:
                SCAN_CACHE["result"], SCAN_CACHE["at"] = loaded
        existing_listings, errors, reports = SCAN_CACHE["result"] if SCAN_CACHE["result"] else ([], [], [])
        by_key = {}
        order = []
        for d in new_listings:
            key = d.get("item_id") or d.get("listing_url") or d.get("title")
            if not key:
                continue
            item = {**d, "lane": source, "seen_at": now}
            if key not in by_key:
                order.append(key)
            by_key[key] = item
        for d in existing_listings:
            key = d.get("item_id") or d.get("listing_url") or d.get("title")
            if not key or key in by_key:
                continue
            order.append(key)
            by_key[key] = d
        merged = [by_key[k] for k in order]
        merged.sort(key=lambda d: d.get("profit", 0), reverse=True)
        SCAN_CACHE["result"] = (merged, errors, reports)
        if SCAN_CACHE["at"] == 0.0:
            SCAN_CACHE["at"] = now
        if not errors:
            _save_disk_scan_cache(SCAN_CACHE["result"], SCAN_CACHE["at"])
        return len(new_listings)


def _worker_feed_path():
    """The monitoring worker's database, or None when the web app must not read it.
    Unit tests and the E2E fake server stay isolated unless a test sets WORKER_FEED_DB."""
    if WORKER_FEED_DB:
        return WORKER_FEED_DB
    if os.environ.get("DISABLE_WORKER_FEED") or not _disk_cache_enabled():
        return None
    import alert_store
    return alert_store.DEFAULT_DB


def _load_worker_feed(now=None):
    path = _worker_feed_path()
    if not path:
        return None
    try:
        import alert_store
        return alert_store.read_scan_feed(path, time.time() if now is None else now)
    except Exception:
        app.logger.exception("could not read the monitoring worker's scan feed")
        return None


def _feed_key(listing):
    return alerts.listing_key(listing) or listing.get("title")


def merge_worker_feed(result, at, feed):
    """Combine the web scan cache with the worker's scan feed without changing either.

    For each listing the newer observation wins, so a newer rejection or price change from either
    side replaces an older deal. A complete web scan drops worker rows it did not see that were
    observed before it. The worker's errors and coverage reports join the web ones only when its
    scan is newer than the web scan. Returns (result or None, scanned_at).
    """
    listings, errors, reports = result if result is not None else ([], [], [])
    rows = (feed or {}).get("listings") or []
    meta = (feed or {}).get("meta") or {}
    if not rows and not meta:
        return result, at
    web_complete = result is not None and not errors and all(
        not isinstance(r, dict) or r.get("complete") is not False for r in reports or [])
    merged = {}
    order = []
    for d in listings:
        key = _feed_key(d)
        if not key:
            continue
        observed = float(d.get("seen_at") or at or 0.0)
        if key not in merged:
            order.append(key)
        if key not in merged or observed >= merged[key][0]:
            merged[key] = (observed, d)
    for d in rows:
        key = _feed_key(d)
        observed = float(d.get("feed_observed_at") or 0.0)
        if not key:
            continue
        if key not in merged:
            if web_complete and observed < (at or 0.0):
                continue  # the newer complete web scan no longer found it
            order.append(key)
            merged[key] = (observed, d)
        elif observed > merged[key][0]:
            merged[key] = (observed, d)
    combined = [merged[k][1] for k in order]
    combined.sort(key=lambda d: d.get("profit") or 0, reverse=True)

    worker_at = float(meta.get("finished_at") or meta.get("started_at") or 0.0)
    worker_rows_at = max((float(d.get("feed_observed_at") or 0.0) for d in rows), default=0.0)
    errors, reports = list(errors), list(reports)
    if worker_at > (at or 0.0):
        label = "Monitoring worker"
        errors += [f"{label}: {e}" for e in meta.get("errors") or []]
        for r in meta.get("reports") or []:
            if isinstance(r, dict):
                reports.append({**r, "source": "deal_worker", "scanned_at": worker_at})
        if meta.get("status") == "failed" and not meta.get("errors"):
            errors.append(f"{label}: the last scan failed.")
    scanned_at = max(at or 0.0, worker_at, worker_rows_at)
    return (combined, errors, reports), scanned_at


def get_cached_only():
    """Return existing memory or disk scan cache, merged with the worker's scan feed, without hitting eBay."""
    with SCAN_LOCK:
        if SCAN_CACHE["result"] is None:
            loaded = _load_disk_scan_cache()
            if loaded is not None:
                SCAN_CACHE["result"], SCAN_CACHE["at"] = loaded
        result, at = SCAN_CACHE["result"], SCAN_CACHE["at"]
    merged, merged_at = merge_worker_feed(result, at, _load_worker_feed())
    if merged is None:
        return None, 0.0
    return merged, merged_at


def cached_scan(refresh=False):
    with SCAN_LOCK:
        if SCAN_CACHE["result"] is None:
            loaded = _load_disk_scan_cache()
            if loaded is not None:
                SCAN_CACHE["result"], SCAN_CACHE["at"] = loaded
        fresh = time.time() - SCAN_CACHE["at"] < config.SCAN_CACHE_SECONDS
        if refresh or not fresh or SCAN_CACHE["result"] is None:
            previous_listings = SCAN_CACHE["result"][0] if SCAN_CACHE["result"] else None
            reports = []
            if previous_listings and _disk_cache_enabled():
                listings, errors = scan_all(reports=reports, previous_listings=previous_listings)
            else:
                listings, errors = scan_all(reports=reports)
            scanned_at = time.time()
            SCAN_CACHE["at"] = scanned_at
            SCAN_CACHE["result"] = None if errors else (listings, errors, reports)
            if not errors:
                _save_disk_scan_cache((listings, errors, reports), scanned_at)
            result, at = (listings, errors, reports), scanned_at
        else:
            result, at = SCAN_CACHE["result"], SCAN_CACHE["at"]
    return merge_worker_feed(result, at, _load_worker_feed())


def read_amount(body, key, label):
    """A price or shipping amount from the request: blank means 0. Raises ValueError with a message for the page."""
    value = body.get(key)
    if value in (None, ""):
        return 0.0
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number.")
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.")
    if not math.isfinite(amount) or amount < 0:
        raise ValueError(f"{label} must be a number of 0 or more.")
    return amount


# ------------------------------------------------------------------
# Deal feed: only unexpired, eligible fixed-price decisions reach the feed
# ------------------------------------------------------------------
# Rejection codes that mean the market price is missing or unusable, not that the listing is overpriced.
PRICE_DATA_REASONS = frozenset({"no_market_data", "comps_insufficient", "comps_stale", "comps_too_dispersed"})
FEED_REASON_LIMIT = 12


def _parse_utc(value):
    """An ISO timestamp as an aware UTC datetime, or None. Naive values are read as UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _cents(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return int(round(value))


def current_decision_version():
    """The decision version this code accepts. Rows decided under another version are rechecked, not shown."""
    version = getattr(config, "DEAL_DECISION_VERSION", None)
    if version:
        return version
    try:
        import deal_decision
    except ImportError:
        return None
    return getattr(deal_decision, "VERSION", None) or getattr(deal_decision, "DECISION_VERSION", None)


def _is_auction(listing):
    return str(listing.get("buying_option") or "").upper() == "AUCTION" or listing.get("lane") == "auction"


def classify_listing(listing, now=None):
    """Where one scanned row belongs: eligible, expired, ineligible, undecided or auction.

    A row counts as eligible only when its stored decision says so, has not expired, matches the
    current decision version and still passes the integer-cents rule at today's minimum discount.
    Rows cached before decisions existed, or with a malformed decision, are "undecided" and never shown.
    """
    if _is_auction(listing):
        return "auction"
    decision = listing.get("deal_decision")
    if not isinstance(decision, dict) or not isinstance(decision.get("eligible"), bool):
        return "undecided"
    version = current_decision_version()
    if version and decision.get("version") != version:
        return "undecided"
    expires = _parse_utc(decision.get("expires_at"))
    now = now or datetime.now(timezone.utc)
    if decision["eligible"] is not True:
        return "ineligible"
    if expires is None or expires <= now:
        return "expired"
    market, delivered = _cents(decision.get("market_cents")), _cents(decision.get("delivered_cents"))
    pct = getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10)
    if not market or market <= 0 or delivered is None or delivered < 0 or 100 * delivered > (100 - pct) * market:
        return "ineligible"
    return "eligible"


def _rank_key(listing):
    decision = listing["deal_decision"]
    match = 2 if listing.get("completes_build") else (1 if listing.get("inventory_reasons") else 0)
    market, delivered = _cents(decision.get("market_cents")), _cents(decision.get("delivered_cents"))
    discount = (market - delivered) / market if market else 0.0
    return (-match, -discount, delivered or 0)


def deal_feed(listings, now=None):
    """Split scanned rows into the feed (eligible deals, matched first) and diagnostics counts."""
    now = now or datetime.now(timezone.utc)
    counts = Counter()
    reasons = Counter()
    deals = []
    no_price = 0
    for d in listings or []:
        kind = classify_listing(d, now)
        counts[kind] += 1
        if kind == "eligible":
            deals.append(d)
        elif kind == "ineligible":
            codes = {c for c in (d.get("deal_decision") or {}).get("reasons") or [] if isinstance(c, str)}
            reasons.update(codes)
            no_price += bool(codes & PRICE_DATA_REASONS)
    diagnostics = {
        "scanned": len(listings or []),
        "eligible": counts["eligible"],
        "rejected": counts["ineligible"],
        "expired": counts["expired"],
        "undecided": counts["undecided"],
        "auctions": counts["auction"],
        "no_price_data": no_price,
        "by_reason": dict(reasons.most_common(FEED_REASON_LIMIT)),
    }
    return deals, diagnostics


def feed_status(diagnostics, errors, coverage, scanned):
    """One honest answer for an empty or full feed."""
    if diagnostics["eligible"]:
        return {"state": "deals", "message": ""}
    if not scanned:
        return {"state": "not_scanned", "message": "No scan has finished yet."}
    incomplete = bool(errors) or any(isinstance(r, dict) and r.get("complete") is False for r in coverage or [])
    if incomplete:
        return {"state": "scan_incomplete",
                "message": "The last scan did not cover every search, so missing deals are possible."}
    considered = diagnostics["scanned"] - diagnostics["auctions"]
    if considered and diagnostics["undecided"] == considered:
        return {"state": "needs_rescan",
                "message": "These results were saved before deal checks existed. Refresh to check them."}
    if diagnostics["rejected"] and diagnostics["no_price_data"] == diagnostics["rejected"]:
        return {"state": "no_price_data",
                "message": "No listing could be checked because dated sold prices are missing or out of date."}
    if diagnostics["expired"] and not diagnostics["rejected"]:
        return {"state": "expired", "message": "Every earlier deal has expired. Refresh to recheck price and availability."}
    return {"state": "no_qualifying_deals", "message": "Nothing in the last scan meets the discount rule."}


def monitoring_health():
    """Worker heartbeat from alerts.worker_health(). Missing or failing health reads as unknown, never as fine."""
    fn = getattr(alerts, "worker_health", None)
    if not callable(fn):
        return {"status": "unknown", "message": "Monitoring health is not available in this version."}
    try:
        health = fn()
    except Exception:
        app.logger.exception("worker_health failed")
        return {"status": "unknown", "message": "Could not read monitoring health."}
    if not isinstance(health, dict):
        return {"status": "unknown", "message": "Monitoring health returned no details."}
    return {"status": "unknown", **health}


def pricing_health():
    """Market data coverage from market_comps.coverage(), when that module exists."""
    try:
        import market_comps
    except ImportError:
        return None
    fn = getattr(market_comps, "coverage", None)
    if not callable(fn):
        return None
    try:
        snapshots = fn()
    except Exception:
        app.logger.exception("market_comps.coverage failed")
        return {"error": "Could not read sold price coverage."}
    if isinstance(snapshots, dict):
        snapshots = list(snapshots.values())
    if not isinstance(snapshots, list):
        return None
    snaps = [s for s in snapshots if isinstance(s, dict)]
    credible = [s for s in snaps if s.get("credible")]
    missing = Counter(code for s in snaps if not s.get("credible") for code in (s.get("reasons") or []) if isinstance(code, str))
    ages = [s.get("age_days") for s in credible if isinstance(s.get("age_days"), (int, float))]
    credible_count = len(credible)
    total_models = len(snaps)
    fallback_count = 0
    if credible_count == 0 and getattr(config, "ALLOW_PRICES_CSV_FALLBACK", False):
        try:
            import prices
            fallback_count = sum(
                1 for (p, m), row in prices.PRICES.items()
                if row.get("kind") != "fallback" and (p, m) not in config.PRICE_REVIEWS and (row.get("value") or 0) > 0
            )
            credible_count = max(credible_count, fallback_count)
            total_models = max(total_models, fallback_count)
        except Exception:
            pass
    return {
        "models": total_models,
        "credible": credible_count,
        "sold_comps_credible": len(credible),
        "fallback_models": fallback_count,
        "not_credible": max(0, total_models - credible_count),
        "by_reason": dict(missing.most_common(FEED_REASON_LIMIT)),
        "oldest_credible_age_days": max(ages) if ages else None,
    }


def _search_names(listings):
    return list(dict.fromkeys([s["name"] for s in config.SEARCHES] + [d.get("search") for d in listings if d.get("search")]))


def deals_payload(listings, errors, reports, scanned_at, cached, stale):
    import ebay_api
    deals, diagnostics = deal_feed(listings)
    deals = sorted(_annotate_inventory_matches(deals), key=_rank_key)
    return {
        "listings": deals,
        "errors": errors,
        "scanned_at": scanned_at,
        "min_discount_pct": getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10),
        "decision_ttl_minutes": getattr(config, "DEAL_DECISION_TTL_MINUTES", None),
        "searches": _search_names(deals),
        "coverage": reports,
        "api_usage": ebay_api.get_api_usage(),
        "diagnostics": diagnostics,
        "feed": feed_status(diagnostics, errors, reports, bool(scanned_at)),
        "monitoring": monitoring_health(),
        "pricing": pricing_health(),
        "cached": cached,
        "stale": stale,
    }


@app.route("/")
def index():
    return render_template("desk.html", sales_tax_rate=config.SALES_TAX_RATE * 100,
                           tax_on_shipping=config.TAX_ON_SHIPPING)


@app.route("/scanner")
def scanner_page():
    """Live assembly scanner. The page itself picks live mode; /assembly serves the same file as a sample."""
    return render_template("assembly.html")


@app.route("/scanner/advanced")
def scanner_advanced_page():
    """Original filterable deal feed, kept for advanced use."""
    return render_template("index.html")


@app.route("/assembly")
def assembly_page():
    return render_template("assembly.html")


def _assembly_discount(raw):
    """Requested minimum discount percent, never below the configured minimum and never 100 or more."""
    floor = int(getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10))
    try:
        pct = int(raw)
    except (TypeError, ValueError):
        return floor
    return min(max(pct, floor), 99)


def _meets_discount(listing, pct):
    """Integer-cents rule: delivered <= (100 - pct)% of market."""
    decision = listing.get("deal_decision") or {}
    market, delivered = _cents(decision.get("market_cents")), _cents(decision.get("delivered_cents"))
    return bool(market and market > 0 and delivered is not None and delivered >= 0
                and 100 * delivered <= (100 - pct) * market)


@app.route("/api/assembly")
def api_assembly():
    """Build plan from eligible cached deals plus owned inventory. Never calls eBay unless refresh=1."""
    import shopping_plan
    pct = _assembly_discount(request.args.get("discount"))
    if request.args.get("refresh") == "1":
        res, at = cached_scan(refresh=True)
    else:
        res, at = get_cached_only()
    listings, errors, reports = res if res is not None else ([], [], [])
    deals, diagnostics = deal_feed(listings)
    eligible = sorted((d for d in deals if _meets_discount(d, pct)), key=_rank_key)
    diagnostics["eligible_at_discount"] = len(eligible)
    status_counts = {**diagnostics, "eligible": len(eligible)}
    try:
        plan = shopping_plan.recommend_build(eligible, inventory.load_inventory())
    except Exception:
        app.logger.exception("recommend_build failed")
        plan = None
        errors = list(errors) + ["Could not build a shopping plan."]
    return jsonify({
        "plan": plan,
        "listings": eligible,
        "discount_pct": pct,
        "min_discount_pct": getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10),
        "pricing": pricing_health(),
        "monitoring": monitoring_health(),
        "feed": feed_status(status_counts, errors, reports, bool(at)),
        "diagnostics": diagnostics,
        "scanned_at": at or None,
        "coverage": reports,
        "errors": errors,
    })


def _annotate_inventory_matches(listings):
    """Tag listings that match owned inventory so the scanner can highlight build-completers."""
    if not listings:
        return listings
    try:
        items = inventory.load_inventory()
        if not items:
            return listings
        matches = inventory.suggest_purchases(items, listings, limit=len(listings))
    except Exception:
        return listings
    by_key = {}
    for m in matches:
        key = m.get("item_id") or m.get("listing_url") or m.get("title")
        if key:
            by_key[key] = m
    if not by_key:
        return listings
    out = []
    for d in listings:
        key = d.get("item_id") or d.get("listing_url") or d.get("title")
        match = by_key.get(key)
        if match:
            out.append({
                **d,
                "inventory_reasons": match["reasons"],
                "completes_build": match.get("completes_build", False),
                "shelf_local_profit": match.get("shelf_local_profit"),
                "cash_to_finish": match.get("cash_to_finish"),
            })
        else:
            out.append(d)
    return out


@app.route("/api/deals")
def api_deals():
    """The deal feed: eligible, unexpired fixed-price decisions only. Rejections appear only as counts."""
    refresh = request.args.get("refresh") == "1"
    cached_only = request.args.get("cached") == "1"
    if cached_only and not refresh:
        res, at = get_cached_only()
        if res is not None:
            listings, errors, reports = res
            stale = (time.time() - at) >= config.SCAN_CACHE_SECONDS
            return jsonify(deals_payload(listings, errors, reports, at, cached=True, stale=stale))
    (listings, errors, reports), at = cached_scan(refresh)
    return jsonify(deals_payload(listings, errors, reports, at, cached=False, stale=False))


@app.route("/api/monitoring")
@app.route("/api/monitoring/health")
def api_monitoring():
    return jsonify({"monitoring": monitoring_health(), "pricing": pricing_health()})


@app.route("/api/fast-scan")
def api_fast_scan():
    """Run a quick targeted scan of new listings and publish results into the shared scan cache.
    Returns only the eligible deals it found, like /api/deals."""
    import ebay_api
    from scanner import scan_fast_lane
    reports = []
    listings, errors = scan_fast_lane(reports=reports)
    if listings:
        merge_into_scan_cache(listings, source="fast_lane")
    deals, diagnostics = deal_feed(listings)
    return jsonify({
        "listings": sorted(_annotate_inventory_matches(deals), key=_rank_key),
        "errors": errors,
        "scanned_at": time.time(),
        "diagnostics": diagnostics,
        "searches": [s["name"] for s in config.FAST_LANE_SEARCHES],
        "coverage": reports,
        "api_usage": ebay_api.get_api_usage(),
    })


@app.route("/api/usage")
def api_usage():
    import ebay_api
    return jsonify(ebay_api.get_api_usage())


@app.route("/evaluate")
def evaluate_page():
    return render_template("evaluate.html")


@app.route("/api/evaluate", methods=["POST"])
def api_evaluate():
    """
    Score one listing. Send JSON with either:
      {"link": "https://www.ebay.com/itm/..."}                      fetches it from eBay
      {"title": "...", "price": 150, "shipping": 10,
       "description": "..."}                                         any listing, typed by hand
    The typed version can also carry "specifics" (a list of lines), "listing_url" and
    "condition", which the page sends back after a listing was loaded by link.
    """
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        link = body.get("link")
        if link is not None and not isinstance(link, str):
            raise ValueError("The link must be text.")
        if link:
            listing = get_item(link)
        else:
            title = body.get("title") or ""
            if not isinstance(title, str):
                raise ValueError("The title must be text.")
            title = title.strip()
            if len(title) > 500:
                raise ValueError("Enter a listing title under 500 characters.")
            if not title:
                return jsonify({"error": "Enter an eBay link, or a title and price."}), 400
            description = body.get("description") or ""
            if not isinstance(description, str) or len(description) > 30000:
                raise ValueError("Listing text must be under 30,000 characters.")
            specifics = body.get("specifics") or []
            if not isinstance(specifics, list) or len(specifics) > 200 or any(not isinstance(s, str) or len(s) > 1000 for s in specifics):
                raise ValueError("Item specifics must be a list of text lines.")
            listing = {
                "title": title,
                "price": read_amount(body, "price", "Price"),
                "shipping": read_amount(body, "shipping", "Shipping"),
                "condition": str(body.get("condition") or ""),
                "listing_url": str(body.get("listing_url") or ""),
                "post_date": "",
                "specifics": [str(l) for l in specifics][:200],
                "description": [l.strip() for l in description.splitlines() if l.strip()],
            }
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        return jsonify({"error": "Could not load from eBay. Try again or paste the listing text."}), 502
    return jsonify({
        "listing": score_listing(listing, MANUAL_SEARCH),
        "sales_tax_rate": config.SALES_TAX_RATE,
        "tax_on_shipping": config.TAX_ON_SHIPPING,
        "min_profit": config.MIN_PROFIT,
        "min_discount_pct": getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10),
    })


@app.route("/api/desk/analyze", methods=["POST"])
def api_desk_analyze():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        kind = body.get("kind", "pc")
        if not isinstance(kind, str) or kind not in ("pc", "gpu"):
            raise ValueError("Choose a gaming PC or GPU.")
        url = listing_url(body.get("listing_url", ""))
        link = body.get("link")
        if link is not None and (not isinstance(link, str) or len(link) > 2048):
            raise ValueError("Enter an eBay link or item number.")
        if link:
            if not link.strip().isdigit():
                listing_url(link)
                if "ebay.com" not in link.split("/")[2].lower():
                    raise ValueError("Paste Facebook listing text. Only eBay links can be loaded.")
            listing = get_item(link)
        else:
            title = body.get("title")
            description = body.get("description", "")
            condition = body.get("condition", "Not stated")
            specifics = body.get("specifics", [])
            if not isinstance(title, str) or not title.strip() or len(title) > 500:
                raise ValueError("Enter a listing title under 500 characters.")
            if not isinstance(description, str) or len(description) > 30000:
                raise ValueError("Listing text must be under 30,000 characters.")
            if not isinstance(condition, str) or len(condition) > 100:
                raise ValueError("Condition must be text under 100 characters.")
            if not isinstance(specifics, list) or len(specifics) > 200 or any(not isinstance(s, str) or len(s) > 1000 for s in specifics):
                raise ValueError("Item specifics must be a list of text lines.")
            if body.get("price") in (None, ""):
                raise ValueError("Enter the seller's asking price.")
            listing = {"title": title.strip(), "description": description.splitlines(),
                       "price": read_amount(body, "price", "Price"),
                       "shipping": None if body.get("shipping") in (None, "") else read_amount(body, "shipping", "Shipping"),
                       "condition": condition, "listing_url": url, "specifics": specifics}
        return jsonify(analyze(listing, kind))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        app.logger.exception("Desk listing load failed")
        return jsonify({"error": "Could not load from eBay. Try again or paste the listing text."}), 502


@app.route("/api/price", methods=["POST"])
def api_price():
    """Price one part typed by hand: {"part": "gpu", "text": "RTX 3060 12GB"}."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    part, text = body.get("part"), body.get("text")
    text = text.strip() if isinstance(text, str) else ""
    if not isinstance(part, str) or part not in PART_NAMES or not text:
        return jsonify({"error": "Pick a part type and type its model."}), 400
    try:
        return jsonify(price_text(part, text))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/inventory")
def inventory_page():
    return render_template("inventory.html")


def _stock():
    """The lifecycle and reservation module, or None while it is not installed."""
    try:
        import stock
    except ImportError:
        return None
    return stock


def inventory_state(items):
    """Inventory rows, totals and build ideas, plus lifecycle stages and reservations when stock.py exists."""
    state = {
        "items": items,
        "summary": inventory.summarize_inventory(items),
        "builds": inventory.suggest_builds(items),
        "lifecycle": None,
        "reservations": [],
        "return_queue": [],
    }
    stock = _stock()
    if stock is None:
        return state
    try:
        if callable(getattr(stock, "lifecycle_summary", None)):
            state["lifecycle"] = stock.lifecycle_summary(items)
        if callable(getattr(stock, "list_reservations", None)):
            state["reservations"] = stock.list_reservations()
        if callable(getattr(stock, "return_queue", None)):
            state["return_queue"] = stock.return_queue(items)
    except Exception:
        app.logger.exception("Inventory lifecycle summary failed")
    return state


STAGES = ("ordered", "received", "tested", "failed", "returned")


@app.route("/api/inventory/<item_id>/stage", methods=["POST"])
def api_inventory_stage(item_id):
    """Move units through ordered, received, tested, failed or returned. Releases reservations it invalidates."""
    stock = _stock()
    if stock is None or not callable(getattr(stock, "set_stage", None)):
        return jsonify({"error": "Lifecycle tracking is not available yet."}), 501
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    stage = body.get("stage")
    if stage not in STAGES:
        return jsonify({"error": "Choose ordered, received, tested, failed or returned."}), 400
    qty = body.get("qty")
    if qty is not None and (isinstance(qty, bool) or not isinstance(qty, int) or qty < 1):
        return jsonify({"error": "Quantity must be a whole number of 1 or more."}), 400
    test_result = body.get("test_result")
    if test_result is not None:
        if not isinstance(test_result, dict) or test_result.get("status") not in ("pass", "fail"):
            return jsonify({"error": "test_result must be an object with status pass or fail."}), 400
        test_result = {
            "status": test_result["status"],
            "notes": str(test_result.get("notes") or "")[:400],
            "tested_at": test_result.get("tested_at") if isinstance(test_result.get("tested_at"), (int, float)) else time.time(),
        }
    notes = body.get("notes")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
        return jsonify({"error": "Notes must be text under 2,000 characters."}), 400
    try:
        out = stock.set_stage(item_id, stage, qty=qty, test_result=test_result, notes=notes)
    except KeyError:
        return jsonify({"error": "Inventory item not found."}), 404
    except ValueError as e:
        status = 404 if "not found" in str(e).lower() else 400
        return jsonify({"error": str(e)}), status
    if not out:
        return jsonify({"error": "Inventory item not found."}), 404
    items = inventory.load_inventory()
    return jsonify({**(out if isinstance(out, dict) else {}), **inventory_state(items)})


@app.route("/api/reservations", methods=["GET", "POST", "DELETE"])
def api_reservations():
    """Reserve units for a planned build, all or nothing, so two builds cannot claim the same part."""
    stock = _stock()
    if stock is None or not callable(getattr(stock, "reserve", None)):
        return jsonify({"error": "Reservations are not available yet."}), 501
    if request.method == "GET":
        build_key = request.args.get("build_key") or None
        return jsonify({"reservations": stock.list_reservations(build_key=build_key)})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        if request.method == "DELETE":
            build_key = body.get("build_key") or None
            reservation_id = body.get("reservation_id") or None
            if not build_key and not reservation_id:
                raise ValueError("Name a build_key or reservation_id to release.")
            released = stock.release(build_key=build_key, reservation_id=reservation_id)
            return jsonify({"released": released, **inventory_state(inventory.load_inventory())})
        build_key = body.get("build_key")
        allocations = body.get("allocations")
        if not isinstance(build_key, str) or not build_key.strip() or len(build_key) > 200:
            raise ValueError("Name the build to reserve parts for.")
        if not isinstance(allocations, list) or not allocations or len(allocations) > 50:
            raise ValueError("List the parts to reserve.")
        expires_at = body.get("expires_at")
        if expires_at is not None and _parse_utc(expires_at) is None:
            raise ValueError("expires_at must be an ISO date and time.")
        note = body.get("note") or ""
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError("Note must be text under 500 characters.")
        reservation = stock.reserve(build_key.strip(), allocations, reservation_id=body.get("reservation_id"),
                                    expires_at=expires_at, note=note)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"reservation": reservation, **inventory_state(inventory.load_inventory())}), 201


@app.route("/api/inventory", methods=["GET", "POST"])
def api_inventory():
    if request.method == "GET":
        items = inventory.load_inventory()
        return jsonify(inventory_state(items))
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        created = inventory.add_item(body)
        items = inventory.load_inventory()
        return jsonify({"item": created, **inventory_state(items)}), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/inventory/<item_id>", methods=["PUT", "DELETE"])
def api_inventory_item(item_id):
    if request.method == "DELETE":
        try:
            deleted = inventory.delete_item(item_id)
        except inventory.ReservedItemError as e:
            return jsonify({
                "error": str(e),
                "code": "reserved",
                "item_id": e.item_id,
                "reservations": [
                    {"reservation_id": r.get("id"), "build_key": r.get("build_key"),
                     "qty": int(r.get("qty") or 0), "expires_at": r.get("expires_at")}
                    for r in e.holds
                ],
            }), 409
        if not deleted:
            return jsonify({"error": "Inventory item not found."}), 404
        items = inventory.load_inventory()
        return jsonify(inventory_state(items))
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        updated = inventory.update_item(item_id, body)
        if not updated:
            return jsonify({"error": "Inventory item not found."}), 404
        items = inventory.load_inventory()
        return jsonify({"item": updated, **inventory_state(items)})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/inventory/recommendations")
def api_inventory_recommendations():
    items = inventory.load_inventory()
    cached, _ = get_cached_only()
    listings = cached[0] if cached else []
    if not listings and request.args.get("scan") == "1":
        (listings, _, _), _ = cached_scan(refresh=False)
    # Purchases come only from eligible deals, so the shelf never recommends a listing the feed rejected.
    deals, diagnostics = deal_feed(listings)
    plan = None
    try:
        import build_planner
        if callable(getattr(build_planner, "plan_builds", None)):
            plan = build_planner.plan_builds(items, deals)
    except ImportError:
        pass
    except Exception:
        app.logger.exception("Build plan failed")
    return jsonify({
        "plan": plan,
        "builds": inventory.suggest_builds(items),
        "purchases": inventory.suggest_purchases(items, deals) if deals else [],
        "scan_loaded": bool(listings),
        "eligible_deals": diagnostics["eligible"],
        "min_discount_pct": getattr(config, "DEAL_MIN_DISCOUNT_PCT", 10),
    })


@app.route("/api/bin-price", methods=["POST"])
def api_bin_price():
    """On-demand strict active Buy-It-Now lookup for one part model."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    part = str(body.get("part") or "").strip().lower()
    model = str(body.get("model") or "").strip()
    force = bool(body.get("refresh"))
    if part not in active_bin.PART_CATEGORIES or not model:
        return jsonify({"error": "Provide a valid part (cpu, mobo, ram, gpu) and model."}), 400
    res = active_bin.fetch_active_bin(part, model, force_refresh=force)
    if not res:
        return jsonify({"error": f"Fewer than {config.ACTIVE_BIN_MIN_COMPS} clean active BIN listings found for '{model}'."}), 404
    return jsonify(res)


@app.route("/api/triage", methods=["GET", "POST"])
def api_triage():
    if request.method == "GET":
        return jsonify(triage.load_triage())
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    action = str(body.get("action") or "dismiss").strip().lower()
    item_id = str(body.get("item_id") or "").strip()
    if not item_id:
        return jsonify({"error": "Missing item_id."}), 400
    try:
        if action == "restore":
            state = triage.restore_listing(item_id)
        else:
            state = triage.dismiss_listing(item_id, price=body.get("price", 0), title=body.get("title", ""))
        return jsonify(state)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/triage/bought", methods=["POST"])
def api_triage_bought():
    """Mark a scanner/desk listing as bought and atomically move its identified parts
    and detected extras (storage, PSU, case, cooler) into /inventory."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    item_id = str(body.get("item_id") or "").strip()
    if not item_id:
        return jsonify({"error": "Missing item_id."}), 400

    title = str(body.get("title") or "").strip()
    try:
        if body.get("landed_cost") not in (None, ""):
            total_paid = read_amount(body, "landed_cost", "Landed cost")
        else:
            total_paid = read_amount(body, "price", "Price")
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    raw_parts = body.get("parts")
    if raw_parts is None:
        raw_parts = []
    if not isinstance(raw_parts, list):
        return jsonify({"error": "parts must be a list."}), 400
    parts = [p for p in raw_parts if isinstance(p, dict)]

    raw_extras = body.get("extras") or []
    extras = [e for e in raw_extras if isinstance(e, dict)] if isinstance(raw_extras, list) else []

    extra_cat_map = {
        "storage": "storage",
        "power supply": "psu",
        "psu": "psu",
        "case": "case",
        "cooler": "cooler",
    }

    total_val = 0.0
    for p in parts:
        try:
            v = float(p.get("value") or 0.0)
            if math.isfinite(v) and v > 0:
                total_val += v
        except (TypeError, ValueError):
            pass

    # Hold triage._LOCK across the entire check -> inventory insert -> mark_bought transaction
    # so concurrent double-clicks can never duplicate inventory rows.
    with triage._LOCK:
        existing_state = triage.load_triage()
        already = existing_state.get("bought", {}).get(item_id)
        if already:
            return jsonify({
                "triage": existing_state,
                "added_inventory_ids": list(already.get("inventory_ids") or []),
                "already_bought": True,
            })

        added_ids = []
        try:
            if parts:
                for p in parts:
                    cat = p.get("part") if p.get("part") in inventory.CATEGORIES else "other"
                    try:
                        pval = float(p.get("value") or 0.0)
                        pval = pval if math.isfinite(pval) and pval > 0 else 0.0
                    except (TypeError, ValueError):
                        pval = 0.0
                    share = (pval / total_val) if total_val > 0 else (1.0 / len(parts))
                    try:
                        qty = max(1, int(p.get("quantity") or 1))
                    except (TypeError, ValueError):
                        qty = 1
                    unit_cost = round((total_paid * share) / qty, 2)
                    created = inventory.add_item({
                        "category": cat,
                        "name": str(p.get("model") or title or "Purchased Part")[:180],
                        "quantity": qty,
                        "unit_cost": unit_cost,
                        "notes": f"Bought from listing {item_id}",
                    })
                    added_ids.append(created["id"])
                for ex in extras:
                    ex_cat = extra_cat_map.get(str(ex.get("name") or "").strip().lower())
                    ex_model = str(ex.get("model") or ex.get("name") or "").strip()
                    if ex_cat and ex_model:
                        created = inventory.add_item({
                            "category": ex_cat,
                            "name": ex_model[:180],
                            "quantity": 1,
                            "unit_cost": 0.0,
                            "notes": f"Included extra from listing {item_id}",
                        })
                        added_ids.append(created["id"])
            elif title:
                created = inventory.add_item({
                    "category": "other",
                    "name": title[:180],
                    "quantity": 1,
                    "unit_cost": round(total_paid, 2),
                    "notes": f"Bought from listing {item_id}",
                })
                added_ids.append(created["id"])
            state = triage.mark_bought(item_id, price=total_paid, title=title, inventory_ids=added_ids)
            return jsonify({"triage": state, "added_inventory_ids": added_ids})
        except ValueError as e:
            for inv_id in added_ids:
                try:
                    inventory.delete_item(inv_id)
                except Exception:
                    pass
            return jsonify({"error": str(e)}), 400


@app.route("/api/auctions")
def api_auctions():
    """Fetch ending-soon local-flip auctions for high-demand GPUs and combos."""
    try:
        listings = alerts.scan_ending_auctions_watchlist()
        return jsonify({"listings": listings, "window_minutes": config.AUCTION_WINDOW_MINUTES})
    except Exception as e:
        return jsonify({"error": str(e), "listings": []}), 502


@app.route("/api/alerts/check", methods=["POST"])
def api_alerts_check():
    res, _ = get_cached_only()
    listings = res[0] if res else []
    if not listings:
        (listings, _, _), _ = cached_scan(refresh=False)
    # Alerts see the same eligible set as the feed, so they cannot disagree with it.
    deals, _ = deal_feed(listings)
    outcome = alerts.check_and_send_alerts(deals)
    return jsonify(outcome)


@app.route("/api/builds", methods=["GET", "POST"])
def api_builds():
    if request.method == "GET":
        builds = inventory.load_builds()
        return jsonify({"builds": builds, "summary": inventory.summarize_builds(builds)})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        created = inventory.add_build(body)
        builds = inventory.load_builds()
        items = inventory.load_inventory()
        return jsonify({
            "build": created,
            "builds": builds,
            "summary": inventory.summarize_builds(builds),
            "inventory": inventory_state(items),
        }), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/builds/<build_id>", methods=["PUT", "DELETE"])
def api_build_item(build_id):
    if request.method == "DELETE":
        if not inventory.delete_build(build_id):
            return jsonify({"error": "Build not found."}), 404
        builds = inventory.load_builds()
        items = inventory.load_inventory()
        return jsonify({
            "builds": builds,
            "summary": inventory.summarize_builds(builds),
            "inventory": inventory_state(items),
        })
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        updated = inventory.update_build(build_id, body)
        if not updated:
            return jsonify({"error": "Build not found."}), 404
        builds = inventory.load_builds()
        items = inventory.load_inventory()
        return jsonify({
            "build": updated,
            "builds": builds,
            "summary": inventory.summarize_builds(builds),
            "inventory": inventory_state(items),
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


if __name__ == "__main__":
    # Monitoring and alert delivery run in their own supervised process: `python deal_worker.py`.
    # This web process only reads its health through alerts.worker_health().
    # start_background_poller does nothing unless DEAL_WORKER_IN_PROCESS=1.
    alerts.start_background_poller()
    debug_mode = os.getenv("FLASK_DEBUG") == "1"
    # FLASK_DEBUG=1 turns on auto-reload and the in-browser debugger. Keep it off on shared networks.
    app.run(debug=debug_mode)
