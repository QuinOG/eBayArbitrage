"""
Alert gate and message formatting for deal notifications.

Fixed price listings alert only when the scanner's `deal_decision` says the
listing is an eligible market deal. No profit floor or local flip estimate can
override that decision. Ending-soon auctions keep their own gate, because a
current bid is not a purchase price.

Monitoring and delivery run in deal_worker.py, a separate process with a durable
SQLite queue (alert_store.py). See docs/monitoring.md.

Usage:
  python alerts.py --once           run one worker cycle (scan, queue, deliver)
  python alerts.py --watch          run the worker until stopped
  python alerts.py --health         print worker health as JSON
  python alerts.py --test-email     send a sample alert to ALERT_EMAIL_TO
"""

import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import html
import json
import math
import os
import smtplib
import threading

from dotenv import load_dotenv

import config
import ebay_api
import scanner
import triage

_POLLER_LOCK = threading.Lock()
_POLLER_STARTED = False


# ---------------------------------------------------------------- formatting
def _signed(amount, decimals=2):
    val = float(amount or 0.0)
    sign = "+" if val > 0 else ("-" if val < 0 else "")
    return f"{sign}${abs(val):.{decimals}f}"


def _usd_cents(cents):
    return f"${int(cents) / 100:,.2f}"


def _pct(value):
    """Discount percent for display, rounded down so 9.96% never shows as 10%."""
    try:
        return f"{math.floor(float(value) * 10) / 10:g}%"
    except (TypeError, ValueError):
        return "?%"


def _minutes_remaining(end_date, now=None):
    end = _parse_utc(end_date)
    if end is None:
        return None
    now = _now_dt(now)
    return (end - now).total_seconds() / 60.0


def _now_dt(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now
    return datetime.fromtimestamp(float(now), timezone.utc)


def _parse_utc(value):
    """Parse an ISO timestamp. Returns an aware UTC datetime, or None if missing, naive or invalid."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _evidence_lines(evidence):
    """Working-condition excerpts from condition_evidence.

    deal_decision.condition_evidence() returns {"status", "working": [{"source", "text"}], ...}.
    A string, a list of strings or a list of {"source", "excerpt"|"text"} dicts also works.
    """
    if isinstance(evidence, str):
        items = [evidence]
    elif isinstance(evidence, dict):
        items = evidence.get("working") if isinstance(evidence.get("working"), list) else [evidence]
    elif isinstance(evidence, (list, tuple)):
        items = list(evidence)
    else:
        return []
    out = []
    for item in items:
        if isinstance(item, dict):
            text = item.get("excerpt") or item.get("text") or item.get("quote") or ""
            source = item.get("source") or item.get("field")
            if text:
                out.append(f'{source}: "{text}"' if source else f'"{text}"')
        elif isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


# ------------------------------------------------------------------ the gate
def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate_deal_decision(dd, now=None):
    """Check the scanner's deal_decision contract. Returns (ok, reason).

    Required: eligible (bool True), expires_at (ISO UTC, in the future),
    market_cents (int > 0), delivered_cents (int >= 0, below market_cents),
    discount_pct (number), sample_count (int), condition_evidence (non-empty).
    """
    if not isinstance(dd, dict):
        return False, "no deal_decision"
    if dd.get("eligible") is not True:
        reasons = dd.get("reasons") or dd.get("exclusion_reasons")
        return False, "not eligible" + (f": {reasons}" if reasons else "")
    expires = _parse_utc(dd.get("expires_at"))
    if expires is None:
        return False, "deal_decision.expires_at missing or not ISO UTC"
    if expires <= _now_dt(now):
        return False, "deal_decision expired"
    market, delivered = dd.get("market_cents"), dd.get("delivered_cents")
    if not _is_int(market) or market <= 0:
        return False, "deal_decision.market_cents must be a positive integer"
    if not _is_int(delivered) or delivered < 0:
        return False, "deal_decision.delivered_cents must be a non-negative integer"
    if delivered >= market:
        return False, "deal_decision is eligible but delivered cost is not below market"
    pct = dd.get("discount_pct")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not math.isfinite(pct):
        return False, "deal_decision.discount_pct must be a number"
    if not _is_int(dd.get("sample_count")):
        return False, "deal_decision.sample_count must be an integer"
    if not _evidence_lines(dd.get("condition_evidence")):
        return False, "deal_decision.condition_evidence is empty"
    return True, ""


def listing_key(listing):
    """Stable key per listing and variation, or None when the listing has no ID."""
    base = listing.get("item_id") or listing.get("listing_url")
    if not base:
        return None
    variation = listing.get("variation_id") or (listing.get("deal_decision") or {}).get("variation_id")
    return f"{base}:{variation}" if variation else str(base)


def _auction_decision(listing, now):
    auction_window = getattr(config, "AUCTION_ALERT_MINUTES", 45)
    auction_headroom = getattr(config, "AUCTION_MIN_HEADROOM", 25.0)
    if not listing.get("flip_ready", True):
        return False, "auction not flip ready"
    if listing.get("shipping_unknown"):
        return False, "auction shipping unknown"
    mins_left = _minutes_remaining(listing.get("end_date"), now)
    if mins_left is None:
        return False, "auction end time unknown"
    if mins_left <= 0:
        return False, "auction ended"
    if mins_left > auction_window:
        return False, f"auction ends in more than {auction_window} minutes"
    lf = listing.get("local_flip") or {}
    headroom = float(lf.get("max_auction_bid", 0.0)) - float(listing.get("price") or 0.0)
    if not lf.get("applicable"):
        return False, "no local flip estimate for auction"
    if not _local_id_reliable(listing):
        return False, "auction hardware identification unreliable"
    if headroom < auction_headroom:
        return False, f"auction bid headroom below ${auction_headroom:.2f}"
    return True, ""


def _cents(dollars):
    try:
        value = float(dollars or 0.0)
    except (TypeError, ValueError):
        return None
    return int(round(value * 100)) if math.isfinite(value) else None


def alert_decision(listing, now=None, triage_state=None):
    """Decide whether one listing should alert.

    Returns a JSON-safe dict: alert (bool), kind ('fixed' | 'auction'), reason,
    listing_key, revision, delivered_cents, market_cents, expires_at (epoch seconds).
    """
    key = listing_key(listing)
    is_auction = listing.get("buying_option") == "AUCTION"
    out = {"alert": False, "kind": "auction" if is_auction else "fixed", "reason": "",
           "listing_key": key, "revision": "", "delivered_cents": None, "market_cents": None,
           "expires_at": None}
    if key is None:
        out["reason"] = "listing has no item ID or URL"
        return out

    if is_auction:
        end = _parse_utc(listing.get("end_date"))
        out["expires_at"] = end.timestamp() if end else None
        out["revision"] = "auction"
        out["delivered_cents"] = _cents((listing.get("price") or 0) + (listing.get("shipping") or 0)
                                        + (listing.get("tax") or 0))
        ok, reason = _auction_decision(listing, now)
    else:
        dd = listing.get("deal_decision")
        ok, reason = validate_deal_decision(dd, now)
        if isinstance(dd, dict):
            if _is_int(dd.get("delivered_cents")):
                out["delivered_cents"] = dd["delivered_cents"]
            if _is_int(dd.get("market_cents")):
                out["market_cents"] = dd["market_cents"]
            expires = _parse_utc(dd.get("expires_at"))
            out["expires_at"] = expires.timestamp() if expires else None
        explicit = listing.get("revision") or (dd.get("listing_revision") if isinstance(dd, dict) else None)
        cents = out["delivered_cents"]
        out["revision"] = (f"{explicit}:" if explicit else "") + f"c{cents if cents is not None else 'x'}"

    if ok and triage_state is not None:
        if triage.is_hidden(listing.get("item_id") or listing.get("listing_url"), listing.get("price", 0), triage_state):
            ok, reason = False, "dismissed or bought in triage"
    out["alert"] = bool(ok)
    out["reason"] = reason
    return out


def _local_id_reliable(deal):
    """True when hardware identification is clean enough to trust local_flip math."""
    parts = deal.get("parts") or []
    if not parts:
        return False
    part_kinds = {p.get("part") for p in parts if p.get("model")}
    if not (part_kinds & {"gpu", "cpu", "mobo"}):
        return False
    missing_kinds = {m.get("part") for m in (deal.get("missing") or []) if isinstance(m, dict)}
    if "gpu" in missing_kinds and "cpu" not in part_kinds:
        return False
    flags_low = " ".join(deal.get("flags") or []).lower()
    if any(bad in flags_low for bad in (
        "conflicting", "names several", "damaged", "not working", "for parts",
        "untested", "as-is", "accessory or an empty box", "lot of", "vram unknown",
    )):
        return False
    return True


def filter_alert_candidates(listings, sent_map=None, triage_state=None, now=None):
    """Listings that pass alert_decision and were not already delivered at this price or lower.

    sent_map maps listing_key -> {"delivered_cents": int}. The durable worker uses
    alert_store's per-channel suppression instead; this pure form serves previews and tests.
    """
    sent = sent_map or {}
    tri = triage_state if triage_state is not None else triage.load_triage()
    candidates = []
    for d in listings:
        decision = alert_decision(d, now=now, triage_state=tri)
        if not decision["alert"]:
            continue
        prev = sent.get(decision["listing_key"])
        if prev is not None:
            prev_cents = prev.get("delivered_cents")
            new_cents = decision["delivered_cents"]
            if prev_cents is None or new_cents is None or new_cents >= prev_cents:
                continue
        candidates.append(d)
    candidates.sort(key=_rank_key, reverse=True)
    return candidates


def _rank_key(d):
    dd = d.get("deal_decision") or {}
    if d.get("buying_option") == "AUCTION":
        lf = d.get("local_flip") or {}
        return (0, float(lf.get("max_auction_bid", 0.0)) - float(d.get("price") or 0.0))
    return (1, float(dd.get("discount_pct") or 0.0))


# ------------------------------------------------------------------ messages
def _buy_limits(deal):
    """Local flip estimate for display only. It never decides whether a fixed price listing alerts."""
    lf = deal.get("local_flip") or {}
    if not lf.get("applicable") and deal.get("parts"):
        try:
            import local_flip
            lf = local_flip.estimate_local_flip(deal, deal.get("parts") or [], extras=deal.get("extras"))
        except Exception:
            lf = {}
    return lf


def deal_summary(deal):
    """One-line headline, e.g. 'RTX 3060 Ti, $160.00 delivered, 20% below $200.00.'"""
    dd = deal.get("deal_decision") or {}
    name = dd.get("variant") or dd.get("model") or deal.get("title") or "Listing"
    if deal.get("buying_option") == "AUCTION" or not dd:
        bid = float(deal.get("price") or 0.0)
        return f"{name}, current bid ${bid:.2f}, auction"
    return (f"{name}, {_usd_cents(dd['delivered_cents'])} delivered, "
            f"{_pct(dd.get('discount_pct'))} below {_usd_cents(dd['market_cents'])}.")


def _fixed_lines(deal, inv_reasons):
    dd = deal.get("deal_decision") or {}
    lines = [deal_summary(deal)]
    snap = dd.get("market") if isinstance(dd.get("market"), dict) else {}
    market = f"Market: {dd.get('sample_count', 0)} sold comps"
    if snap.get("age_days") is not None:
        market += f", newest {snap['age_days']} days old"
    if snap.get("snapshot_id"):
        market += f" (snapshot {snap['snapshot_id']})"
    lines.append(market)
    if _is_int(dd.get("max_delivered_cents")):
        lines.append(f"Limit {_usd_cents(dd['max_delivered_cents'])} delivered")
    cost = dd.get("cost") if isinstance(dd.get("cost"), dict) else {}
    for assumption in (cost.get("assumptions") or [])[:2]:
        lines.append(f"Cost assumption: {assumption}")
    for ev in _evidence_lines(dd.get("condition_evidence"))[:3]:
        lines.append(f"Condition evidence: {ev}")
    evidence = dd.get("condition_evidence")
    if isinstance(evidence, dict) and evidence.get("note"):
        lines.append(str(evidence["note"]))
    lf = _buy_limits(deal)
    if lf.get("applicable") and lf.get("local_profit") is not None:
        lines.append(f"Estimated local build profit {_signed(lf['local_profit'], 0)} "
                     f"(estimate only, not part of the deal rule)")
    if inv_reasons:
        lines.append("Inventory match: " + "; ".join(inv_reasons))
    if deal.get("post_date"):
        lines.append(f"Listed {deal['post_date']}")
    return lines


def _auction_lines(deal, inv_reasons):
    lf = _buy_limits(deal)
    lines = [deal_summary(deal)]
    mins = _minutes_remaining(deal.get("end_date"))
    if mins is not None:
        lines.append(f"Ends in {max(0, int(mins))} min")
    if lf.get("applicable"):
        lines.append(f"Max auction bid ${float(lf.get('max_auction_bid', 0.0)):.2f}")
        if lf.get("local_profit") is not None:
            lines.append(f"Estimated local build profit {_signed(lf['local_profit'], 0)}")
    if inv_reasons:
        lines.append("Inventory match: " + "; ".join(inv_reasons))
    return lines


def message_lines(deal, inv_reasons=None):
    if deal.get("buying_option") == "AUCTION":
        return _auction_lines(deal, inv_reasons)
    return _fixed_lines(deal, inv_reasons)


def build_discord_embed(deal, inv_reasons=None):
    lines = message_lines(deal, inv_reasons)
    dd = deal.get("deal_decision") or {}
    is_auction = deal.get("buying_option") == "AUCTION"
    if is_auction:
        lf = _buy_limits(deal)
        fields = [
            {"name": "Current Bid", "value": f"${float(deal.get('price') or 0):.2f}", "inline": True},
            {"name": "Max Auction Bid", "value": f"${float(lf.get('max_auction_bid', 0.0)):.2f}", "inline": True},
        ]
        tag = "AUCTION"
    else:
        fields = [
            {"name": "Delivered", "value": _usd_cents(dd["delivered_cents"]), "inline": True},
            {"name": "Market", "value": _usd_cents(dd["market_cents"]), "inline": True},
            {"name": "Below Market", "value": _pct(dd.get("discount_pct")), "inline": True},
            {"name": "Sold Comps", "value": str(dd.get("sample_count", 0)), "inline": True},
        ]
        if _is_int(dd.get("max_delivered_cents")):
            fields.append({"name": "Limit", "value": _usd_cents(dd["max_delivered_cents"]), "inline": True})
        tag = deal.get("search") or "Deal"
        if deal.get("best_offer"):
            tag = f"{tag} · OBO"
    return {
        "title": f"[{tag}] {(deal.get('title') or 'Listing')[:180]}",
        "url": deal.get("listing_url") or None,
        "description": "\n".join(lines[1:])[:2000] or lines[0],
        "color": 0xF59E0B if is_auction else 0x10B981,
        "fields": fields,
        "footer": {"text": f"PC Deal Desk · {deal.get('condition', 'Used')} · {deal.get('post_date', '')}"},
    }


def build_email_message(deals, inv_matches, sender, recipient):
    """Plain-text + HTML alert for one or more deals. inv_matches maps listing key or title to reasons."""
    inv_matches = inv_matches or {}
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    if len(deals) == 1:
        msg["Subject"] = f"[PC Deal Desk] {deal_summary(deals[0])[:140]}"
    else:
        msg["Subject"] = f"[PC Deal Desk] {len(deals)} new deals"

    plain, cards = [], []
    for d in deals:
        title = d.get("title") or "Listing"
        url = d.get("listing_url") or ""
        reasons = inv_matches.get(listing_key(d)) or inv_matches.get(d.get("item_id")) or inv_matches.get(title) or []
        lines = message_lines(d, reasons)
        plain.append(title)
        plain.extend(f"  {line}" for line in lines)
        if url:
            plain.append(f"  Link: {url}")
        plain.append("")
        items = "".join(f"<li style='margin:3px 0;'>{html.escape(line)}</li>" for line in lines[1:])
        link = (f"<p style='margin:12px 0 0;'><a href='{html.escape(url)}'>Open on eBay</a></p>" if url else "")
        cards.append(
            f"<div style='border:1px solid #ccd5d0;border-radius:8px;padding:14px;margin-bottom:14px;'>"
            f"<h2 style='margin:0 0 6px;font-size:16px;'>{html.escape(title)}</h2>"
            f"<p style='margin:0 0 8px;font-weight:700;'>{html.escape(lines[0])}</p>"
            f"<ul style='margin:0;padding-left:18px;font-size:13px;'>{items}</ul>{link}</div>"
        )
    msg.set_content("\n".join(plain))
    msg.add_alternative(
        "<html><body style='font-family:system-ui,sans-serif;padding:16px;'>"
        "<div style='max-width:640px;margin:0 auto;'>"
        "<h1 style='font-size:18px;margin:0 0 14px;'>PC Deal Desk alerts</h1>"
        f"{''.join(cards)}</div></body></html>",
        subtype="html",
    )
    return msg


def email_settings(env=None):
    env = os.environ if env is None else env
    user = env.get("ALERT_EMAIL_USER", "").strip()
    return {
        "user": user,
        "password": env.get("ALERT_EMAIL_APP_PASSWORD", "").strip().replace(" ", ""),
        "recipient": env.get("ALERT_EMAIL_TO", "").strip() or user,
        "host": env.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
        "port": int(env.get("SMTP_PORT", "465") or 465),
    }


def send_gmail_alert(deals, inv_matches=None):
    """Send one email over SMTP SSL right away, outside the durable queue. Used by --test-email."""
    s = email_settings()
    if not (s["user"] and s["password"] and s["recipient"]):
        return False
    msg = build_email_message(deals, inv_matches or {}, s["user"], s["recipient"])
    with smtplib.SMTP_SSL(s["host"], s["port"], timeout=20) as smtp:
        smtp.login(s["user"], s["password"])
        smtp.send_message(msg)
    return True


# ------------------------------------------------------------------ scanning
def scan_ending_auctions_watchlist():
    """Scan high-liquidity flip GPUs and Combos ending within config.AUCTION_WINDOW_MINUTES."""
    results = []
    for target in config.FLIP_AUCTION_WATCHLIST:
        try:
            raw_items = ebay_api.search_ending_auctions(
                target["category_id"],
                keywords=target.get("keywords", ""),
                minutes=config.AUCTION_WINDOW_MINUTES,
                limit=20,
            )
        except Exception:
            continue
        search_cfg = {"name": target["name"], "parts": target["parts"], "required": target["required"]}
        for item in raw_items:
            scored = scanner.score_listing(item, search_cfg)
            scored["buying_option"] = "AUCTION"
            scored["end_date"] = item.get("end_date", "")
            scored["bid_count"] = item.get("bid_count", 0)
            results.append(scored)
    results.sort(key=lambda d: d.get("profit", 0), reverse=True)
    return results


# --------------------------------------------------------- worker interface
def alerts_configured():
    import deal_worker
    return bool(deal_worker.channels_from_env())


def check_and_send_alerts(listings, webhook_url=None, store=None, channels=None, revalidate=None):
    """Queue alerts for `listings` in the durable store and deliver what is due now.

    Returns {"configured", "channels", "candidates", "queued", "sent", "failed"}.
    """
    import deal_worker
    if channels is None:
        channels = deal_worker.channels_from_env(webhook_url=webhook_url)
    if not channels:
        candidates = filter_alert_candidates(listings)
        return {"configured": False, "channels": [], "candidates": len(candidates),
                "queued": 0, "sent": 0, "failed": 0}
    worker = deal_worker.DealWorker(store=store, channels=channels, revalidate=revalidate)
    processed = worker.process_listings(listings)
    delivered = worker.deliver_due()
    return {
        "configured": True,
        "channels": sorted({c for c, n in delivered["sent_by_channel"].items() if n}),
        "candidates": processed["eligible"],
        "queued": processed["queued"],
        "sent": delivered["sent"],
        "failed": delivered["failed"],
    }


def worker_health(store=None, now=None):
    """JSON-safe monitoring health: heartbeat, scan coverage, queue and last delivery failure."""
    import deal_worker
    return deal_worker.health(store=store, now=now)


def start_background_poller(scan_fn=None, on_listings=None):
    """Legacy hook for app.py and serve_remote.py.

    Monitoring belongs in the separate `python deal_worker.py` process. This starts
    an in-process worker thread only when DEAL_WORKER_IN_PROCESS=1. The scan lease
    still prevents it from scanning alongside a standalone worker.
    """
    global _POLLER_STARTED
    if os.getenv("DEAL_WORKER_IN_PROCESS") != "1":
        print("[alerts] In-process polling is off. Run `python deal_worker.py` for monitoring "
              "(see docs/monitoring.md).")
        return False
    with _POLLER_LOCK:
        if _POLLER_STARTED:
            return False
        _POLLER_STARTED = True
    import deal_worker
    worker = deal_worker.DealWorker(on_listings=on_listings)
    threading.Thread(target=worker.run_forever, name="deal-worker", daemon=True).start()
    return True


def main():
    load_dotenv()
    ap = argparse.ArgumentParser(description="Deal alert worker and tools.")
    ap.add_argument("--once", action="store_true", help="Run one worker cycle, then exit.")
    ap.add_argument("--watch", action="store_true", help="Run the worker until stopped.")
    ap.add_argument("--health", action="store_true", help="Print worker health as JSON.")
    ap.add_argument("--test-email", action="store_true", help="Send a sample alert to ALERT_EMAIL_TO.")
    args = ap.parse_args()

    if args.health:
        print(json.dumps(worker_health(), indent=2))
        return
    if args.test_email:
        sample = [{
            "search": "GPU",
            "title": "TEST ALERT: EVGA RTX 3060 Ti 8GB",
            "listing_url": "https://www.ebay.com",
            "condition": "Used",
            "item_id": "test",
            "price": 150.0,
            "shipping": 10.0,
            "deal_decision": {
                "eligible": True, "variant": "RTX 3060 Ti 8GB", "delivered_cents": 16000,
                "market_cents": 20000, "discount_pct": 20.0, "sample_count": 9,
                "max_delivered_cents": 18000, "expires_at": "2999-01-01T00:00:00Z",
                "condition_evidence": ["Seller: 'Fully working, tested in games'"],
            },
        }]
        ok = send_gmail_alert(sample)
        print("Test email sent." if ok else "Set ALERT_EMAIL_USER and ALERT_EMAIL_APP_PASSWORD in .env first.")
        return

    import deal_worker
    argv = ["--once"] if (args.once or not args.watch) else []
    deal_worker.main(argv)


if __name__ == "__main__":
    main()
