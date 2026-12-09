"""
Background deal poller and Discord webhook alerter.

Watches newly listed eBay deals (and optional ending-soon auctions), filters
for flip-ready, non-dismissed listings that clear your profit minimum, tags
any inventory match, and posts rich embeds to DISCORD_WEBHOOK_URL (set in .env).

Usage:
  python alerts.py --once           run one check and send new alerts
  python alerts.py --watch          poll every config.ALERT_POLL_MINUTES
"""

import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import html
import json
import os
import smtplib
import threading
import time

import requests
from dotenv import load_dotenv

import config
import ebay_api
import inventory
import scanner
import triage

ALERTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "alerts_sent.json")
_LOCK = threading.Lock()
_POLLER_STARTED = False


def load_sent(path=ALERTS_FILE):
    with _LOCK:
        if not os.path.exists(path):
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}


def save_sent(sent, path=ALERTS_FILE):
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sent, f, indent=2)
        os.replace(tmp, path)


def _signed(amount, decimals=2):
    val = float(amount or 0.0)
    sign = "+" if val > 0 else ("-" if val < 0 else "")
    return f"{sign}${abs(val):.{decimals}f}"


def _minutes_remaining(end_date):
    if not end_date:
        return None
    try:
        dt = datetime.fromisoformat(str(end_date).replace("Z", "+00:00"))
        return (dt - datetime.now(timezone.utc)).total_seconds() / 60.0
    except ValueError:
        return None


def _buy_limits(deal):
    """Extract or compute pre-calculated buy limits for alert cards."""
    lf = deal.get("local_flip") or {}
    if not lf.get("applicable") and deal.get("parts"):
        import local_flip
        lf = local_flip.estimate_local_flip(deal, deal.get("parts") or [], extras=deal.get("extras"))
    return lf


def build_discord_embed(deal, inv_reasons=None):
    landed = round((deal.get("price") or 0) + (deal.get("shipping") or 0) + (deal.get("tax") or 0), 2)
    profit = round(deal.get("profit") or 0, 2)
    pv = round(deal.get("parts_value") or 0, 2)
    lf = _buy_limits(deal)
    parts_lines = [
        f"- **{p['model']}** (${p['value']:.2f}, {p['confidence']} {p['kind']})"
        for p in (deal.get("parts") or [])
    ]
    desc = "\n".join(parts_lines) if parts_lines else "See listing for part details."
    if lf.get("applicable"):
        max_item = lf.get("max_item_price", lf.get("max_buy_price", 0.0))
        headroom = lf.get("headroom", round(max_item - float(deal.get("price") or 0.0), 2))
        desc += (
            f"\n\n**Local PC Flip ({lf.get('target_platform') or 'PC'} + {lf.get('target_gpu') or 'GPU'}):** "
            f"Est. sale **${lf['est_local_sale']:.0f}** | Total build **${lf['total_build_cost']:.0f}** | "
            f"Net **{_signed(lf['local_profit'], 0)}** ({lf['local_roi_pct']:.0f}% ROI) | "
            f"Headroom **{_signed(headroom, 2)}**"
        )
    if deal.get("best_offer"):
        desc += "\n**Best Offer accepted** by seller."
    if inv_reasons:
        desc += "\n\n**Inventory match:** " + "; ".join(inv_reasons)
    fields = [
        {"name": "Landed Cost", "value": f"${landed:.2f}", "inline": True},
        {"name": "Strict Value", "value": f"${pv:.2f}", "inline": True},
        {"name": "Part Spread", "value": _signed(profit), "inline": True},
    ]
    if lf.get("applicable"):
        max_item = lf.get("max_item_price", lf.get("max_buy_price", 0.0))
        fields.extend([
            {"name": "Max BIN (item)", "value": f"${max_item:.2f}", "inline": True},
            {"name": "Suggested Offer", "value": f"${lf['max_offer_price']:.2f}", "inline": True},
            {"name": "Max Auction Bid", "value": f"${lf['max_auction_bid']:.2f}", "inline": True},
        ])
    tag = "AUCTION" if deal.get("buying_option") == "AUCTION" else deal.get("search", "Deal")
    if deal.get("best_offer") and tag != "AUCTION":
        tag = f"{tag} · OBO"
    return {
        "title": f"[{tag}] {deal.get('title', 'Listing')[:180]}",
        "url": deal.get("listing_url") or None,
        "description": desc[:2000],
        "color": 0x10B981 if (profit >= config.MIN_PROFIT or lf.get("is_local_deal")) else 0xF59E0B,
        "fields": fields,
        "footer": {"text": f"PC Deal Desk · {deal.get('condition', 'Used')} · {deal.get('post_date', '')}"},
    }


def post_discord(webhook_url, embed):
    resp = requests.post(webhook_url, json={"embeds": [embed]}, timeout=15)
    return 200 <= resp.status_code < 300


def build_email_message(deals, inv_matches, sender, recipient):
    """Build a clean multipart plain-text + HTML Gmail alert for 1 or more deals."""
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    if len(deals) == 1:
        d = deals[0]
        lf0 = _buy_limits(d)
        headline = lf0["local_profit"] if (lf0.get("is_local_deal") and lf0.get("local_profit", 0) > d.get("profit", 0)) else d.get("profit", 0)
        msg["Subject"] = f"[PC Deal Desk] {_signed(headline)} · {(d.get('title') or 'Deal')[:90]}"
    else:
        top = max(max(d.get("profit", 0), (_buy_limits(d).get("local_profit") or 0)) for d in deals)
        msg["Subject"] = f"[PC Deal Desk] {len(deals)} new deals (top {_signed(top)})"

    plain_lines = []
    html_cards = []
    for d in deals:
        landed = round((d.get("price") or 0) + (d.get("shipping") or 0) + (d.get("tax") or 0), 2)
        pv = round(d.get("parts_value") or 0, 2)
        profit = round(d.get("profit") or 0, 2)
        title = d.get("title") or "Listing"
        url = d.get("listing_url") or ""
        iid = d.get("item_id") or url or title
        reasons = inv_matches.get(iid) or inv_matches.get(title) or []
        parts = d.get("parts") or []
        lf = _buy_limits(d)
        max_item = lf.get("max_item_price", lf.get("max_buy_price", 0.0)) if lf.get("applicable") else 0.0
        headroom = lf.get("headroom", round(max_item - float(d.get("price") or 0.0), 2)) if lf.get("applicable") else 0.0

        plain_lines.append(f"{title}{' [Best Offer]' if d.get('best_offer') else ''}")
        plain_lines.append(f"  Landed: ${landed:.2f} | Strict Value: ${pv:.2f} | Spread: {_signed(profit)}")
        if lf.get("applicable"):
            plain_lines.append(
                f"  Local Flip: {_signed(lf['local_profit'], 0)} (Est. Sale ${lf['est_local_sale']:.0f}, Build ${lf['total_build_cost']:.0f})"
            )
            plain_lines.append(
                f"  Limits (item price): Max BIN ${max_item:.2f} ({_signed(headroom)} headroom) | Suggested Offer ${lf['max_offer_price']:.2f} | Max Bid ${lf['max_auction_bid']:.2f}"
            )
        for p in parts:
            plain_lines.append(f"  - {p['model']}: ${p['value']:.2f} ({p['confidence']} {p['kind']})")
        if reasons:
            plain_lines.append("  Inventory match: " + "; ".join(reasons))
        if url:
            plain_lines.append(f"  Link: {url}")
        plain_lines.append("")

        parts_html = "".join(
            f"<li style='margin:3px 0;color:#cbd5d0;'><strong>{html.escape(str(p['model']))}</strong>: "
            f"${p['value']:.2f} <span style='color:#94a39c;'>({html.escape(str(p['confidence']))} {html.escape(str(p['kind']))})</span></li>"
            for p in parts
        )
        limits_html = (
            f"<div style='margin:8px 0 10px;padding:8px 10px;background:#0e1d26;border-left:3px solid #38bdf8;color:#e2f1f8;font-family:monospace;font-size:13px;'>"
            f"Local Flip: <strong>{_signed(lf['local_profit'], 0)}</strong> (Sale ${lf['est_local_sale']:.0f} · Headroom {_signed(headroom)})<br>"
            f"Max BIN (item): <strong>${max_item:.2f}</strong> &nbsp;|&nbsp; "
            f"Suggested Offer: <strong>${lf['max_offer_price']:.2f}</strong> &nbsp;|&nbsp; "
            f"Max Bid: <strong>${lf['max_auction_bid']:.2f}</strong></div>"
            if lf.get("applicable") else ""
        )
        inv_html = (
            f"<p style='margin:10px 0 0;padding:8px 10px;background:#0d2b20;border-left:3px solid #10b981;color:#34d399;font-size:13px;'>"
            f"<strong>Inventory match:</strong> {html.escape('; '.join(reasons))}</p>"
            if reasons else ""
        )
        link_html = (
            f"<p style='margin:14px 0 0;'><a href='{html.escape(url)}' "
            f"style='display:inline-block;padding:9px 16px;background:#10b981;color:#04150e;text-decoration:none;border-radius:8px;font-weight:700;'>"
            f"Open on eBay</a></p>"
            if url else ""
        )
        obo_tag = " · Best Offer" if d.get("best_offer") else ""
        spread_color = "#34d399" if profit >= 0 else "#f87171"
        html_cards.append(
            f"<div style='background:#111715;border:1px solid #24302b;border-radius:12px;padding:18px;margin-bottom:16px;'>"
            f"<div style='font-size:12px;color:#94a39c;margin-bottom:4px;'>{html.escape(str(d.get('search', 'Deal')))} · {html.escape(str(d.get('condition', 'Used')))}{obo_tag}</div>"
            f"<h2 style='margin:0 0 10px;font-size:16px;color:#f3f6f4;'>{html.escape(title)}</h2>"
            f"<div style='font-family:monospace;font-size:14px;color:#f3f6f4;margin-bottom:10px;'>"
            f"Landed: <strong>${landed:.2f}</strong> &nbsp;|&nbsp; Strict Value: <strong>${pv:.2f}</strong> &nbsp;|&nbsp; "
            f"Spread: <strong style='color:{spread_color};'>{_signed(profit)}</strong></div>"
            f"{limits_html}"
            f"<ul style='margin:0;padding-left:18px;font-size:13px;'>{parts_html}</ul>"
            f"{inv_html}{link_html}</div>"
        )

    msg.set_content("\n".join(plain_lines))
    msg.add_alternative(
        f"<html><body style='background:#090c0b;color:#f3f6f4;font-family:system-ui,sans-serif;padding:20px;'>"
        f"<div style='max-width:640px;margin:0 auto;'>"
        f"<h1 style='font-size:18px;margin:0 0 16px;color:#34d399;'>PC Deal Desk Alerts</h1>"
        f"{''.join(html_cards)}</div></body></html>",
        subtype="html",
    )
    return msg


def send_gmail_alert(deals, inv_matches=None):
    """Send deal alert email via Gmail SMTP SSL. Returns True if sent."""
    user = os.environ.get("ALERT_EMAIL_USER", "").strip()
    password = os.environ.get("ALERT_EMAIL_APP_PASSWORD", "").strip().replace(" ", "")
    recipient = os.environ.get("ALERT_EMAIL_TO", "").strip() or user
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    port = int(os.environ.get("SMTP_PORT", "465") or 465)
    if not (user and password and recipient):
        return False
    msg = build_email_message(deals, inv_matches or {}, user, recipient)
    with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
        smtp.login(user, password)
        smtp.send_message(msg)
    return True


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
        search_cfg = {
            "name": target["name"],
            "parts": target["parts"],
            "required": target["required"],
        }
        for item in raw_items:
            scored = scanner.score_listing(item, search_cfg)
            scored["buying_option"] = "AUCTION"
            scored["end_date"] = item.get("end_date", "")
            scored["bid_count"] = item.get("bid_count", 0)
            results.append(scored)
    results.sort(key=lambda d: d["profit"], reverse=True)
    return results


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


def filter_alert_candidates(listings, min_profit=None, flip_only=True, sent_map=None, triage_state=None,
                            min_local_profit=None, require_high_confidence=True, min_spec_only=True):
    """Return new, trustworthy, un-alerted, non-dismissed deals worth pinging about."""
    floor = config.ALERT_MIN_PROFIT if min_profit is None else min_profit
    local_floor = getattr(config, "ALERT_MIN_LOCAL_PROFIT", 140.0) if min_local_profit is None else min_local_profit
    auction_window = getattr(config, "AUCTION_ALERT_MINUTES", 45)
    auction_headroom = getattr(config, "AUCTION_MIN_HEADROOM", 25.0)
    sent = sent_map if sent_map is not None else load_sent()
    tri = triage_state if triage_state is not None else triage.load_triage()

    candidates = []
    for d in listings:
        if flip_only and not d.get("flip_ready", True):
            continue
        if min_spec_only and not d.get("meets_min_spec", True):
            continue
        if require_high_confidence and d.get("shipping_unknown"):
            continue

        conf = d.get("confidence")
        lf = d.get("local_flip") or {}
        is_auction = d.get("buying_option") == "AUCTION"

        if is_auction:
            # Auctions only alert close to closing with genuine snipe headroom under max_auction_bid.
            mins_left = _minutes_remaining(d.get("end_date"))
            if mins_left is not None and (mins_left <= 0 or mins_left > auction_window):
                continue
            headroom = float(lf.get("max_auction_bid", 0.0)) - float(d.get("price") or 0.0)
            if not (lf.get("applicable") and _local_id_reliable(d) and headroom >= auction_headroom):
                continue
        else:
            part_conf_ok = (not require_high_confidence) or (conf not in ("low", "none"))
            part_ok = part_conf_ok and d.get("profit", 0) >= floor
            # Local-flip alerts gate on hardware ID quality, not legacy part-price confidence
            # (a chipset-fallback board or 3-comp active BIN shouldn't hide a $180 local build flip).
            local_ok = bool(
                lf.get("is_local_deal")
                and lf.get("local_profit", 0) >= local_floor
                and (not require_high_confidence or _local_id_reliable(d))
            )
            if not (part_ok or local_ok):
                continue

        iid = d.get("item_id") or d.get("listing_url") or d.get("title")
        if triage.is_hidden(iid, d.get("price", 0), tri):
            continue
        prev = sent.get(iid)
        if prev is not None and float(prev.get("price", 0)) <= float(d.get("price", 0)) + 0.01:
            continue  # already alerted at this price or lower
        candidates.append(d)
    candidates.sort(
        key=lambda d: (
            (d.get("local_flip") or {}).get("headroom", -9999) if (d.get("local_flip") or {}).get("is_local_deal") else -9999,
            max(d.get("profit", 0), (d.get("local_flip") or {}).get("local_profit", 0)),
        ),
        reverse=True,
    )
    return candidates


def check_and_send_alerts(listings, webhook_url=None, sent_path=ALERTS_FILE, triage_path=triage.TRIAGE_FILE):
    """Filter listings and send Gmail (and/or Discord) notifications for new flip-ready deals."""
    discord_url = webhook_url if webhook_url is not None else os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    gmail_ready = bool(os.environ.get("ALERT_EMAIL_USER", "").strip() and os.environ.get("ALERT_EMAIL_APP_PASSWORD", "").strip())

    sent = load_sent(sent_path)
    tri = triage.load_triage(triage_path)
    candidates = filter_alert_candidates(listings, sent_map=sent, triage_state=tri)

    inv_items = inventory.load_inventory()
    inv_matches = {}
    for m in inventory.suggest_purchases(inv_items, candidates, limit=50):
        key = m.get("item_id") or m.get("listing_url") or m.get("title")
        if key:
            inv_matches[key] = m["reasons"]
        if m.get("title"):
            inv_matches[m["title"]] = m["reasons"]

    if not gmail_ready and not discord_url:
        return {"configured": False, "channels": [], "candidates": len(candidates), "sent": 0}

    batch = candidates[:config.ALERT_MAX_PER_RUN]
    sent_ids = set()
    channels = []

    if gmail_ready and batch:
        try:
            if send_gmail_alert(batch, inv_matches=inv_matches):
                channels.append("gmail")
                for deal in batch:
                    sent_ids.add(deal.get("item_id") or deal.get("listing_url") or deal.get("title"))
        except Exception:
            pass

    if discord_url and batch:
        discord_ok = False
        for deal in batch:
            iid = deal.get("item_id") or deal.get("listing_url") or deal.get("title")
            reasons = inv_matches.get(iid) or inv_matches.get(deal.get("title"))
            embed = build_discord_embed(deal, inv_reasons=reasons)
            try:
                if post_discord(discord_url, embed):
                    discord_ok = True
                    sent_ids.add(iid)
            except requests.RequestException:
                break
        if discord_ok:
            channels.append("discord")

    if sent_ids:
        for deal in batch:
            iid = deal.get("item_id") or deal.get("listing_url") or deal.get("title")
            if iid in sent_ids:
                sent[iid] = {"price": deal.get("price", 0), "title": deal.get("title", "")[:160], "at": time.time()}
        save_sent(sent, sent_path)
    return {"configured": True, "channels": channels, "candidates": len(candidates), "sent": len(sent_ids)}


def alerts_configured():
    return bool(
        os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        or (os.environ.get("ALERT_EMAIL_USER", "").strip() and os.environ.get("ALERT_EMAIL_APP_PASSWORD", "").strip())
    )


def start_background_poller(scan_fn=None, on_listings=None):
    """Start a daemon thread that polls fast-lane eBay deals + periodic ending auctions,
    publishes them into the shared UI cache via on_listings, and fires alerts."""
    global _POLLER_STARTED
    if _POLLER_STARTED:
        return False
    _POLLER_STARTED = True

    def _loop():
        base_interval = max(60, int(config.ALERT_POLL_MINUTES * 60))
        auction_every = max(1, int(getattr(config, "AUCTION_POLL_EVERY_N", 3)))
        cycle = 0
        time.sleep(5)  # brief startup grace period instead of waiting a full interval
        while True:
            sleep_for = base_interval
            try:
                usage = ebay_api.get_api_usage()
                limit = max(1, usage["daily_limit"])
                if usage["calls"] < limit:
                    fast_listings, fast_errors = scanner.scan_fast_lane()
                    if fast_errors:
                        print(f"[deal-poller] fast-lane warnings: {fast_errors}")
                    auction_listings = []
                    if cycle % auction_every == 0 and not ebay_api.budget_exhausted(reserve=50):
                        auction_listings = scan_ending_auctions_watchlist()
                    combined = list(fast_listings) + list(auction_listings)
                    if combined:
                        if callable(on_listings):
                            try:
                                on_listings(combined)
                            except Exception as exc:
                                print(f"[deal-poller] cache publish error: {exc}")
                        check_and_send_alerts(combined)
                    # Back off smoothly if we've used >75% of the daily Browse API budget.
                    ratio = ebay_api.get_api_usage()["calls"] / limit
                    if ratio >= 0.90:
                        sleep_for = base_interval * 4
                    elif ratio >= 0.75:
                        sleep_for = base_interval * 2
                else:
                    sleep_for = base_interval * 5
            except Exception as exc:
                print(f"[deal-poller] poll error: {exc}")
            cycle += 1
            time.sleep(sleep_for)

    t = threading.Thread(target=_loop, name="deal-poller", daemon=True)
    t.start()
    return True


def main():
    load_dotenv()
    ap = argparse.ArgumentParser(description="Poll eBay deals and send Gmail / Discord alerts.")
    ap.add_argument("--once", action="store_true", help="Run one scan and alert pass, then exit.")
    ap.add_argument("--watch", action="store_true", help="Poll continuously every config.ALERT_POLL_MINUTES.")
    ap.add_argument("--test-email", action="store_true", help="Send a test deal alert to ALERT_EMAIL_TO.")
    args = ap.parse_args()

    if args.test_email:
        sample = [{
            "search": "Combo",
            "title": "TEST ALERT: Ryzen 5 5600 + MSI B550M PRO-VDH WIFI (No RAM)",
            "listing_url": "https://www.ebay.com",
            "condition": "Used",
            "price": 135.0,
            "shipping": 0.0,
            "tax": 10.13,
            "parts_value": 195.0,
            "profit": 49.87,
            "parts": [
                {"model": "Ryzen 5 5600", "value": 95.0, "confidence": "high", "kind": "active_bin"},
                {"model": "MSI B550M PRO-VDH WIFI", "value": 100.0, "confidence": "high", "kind": "active_bin"},
            ],
        }]
        ok = send_gmail_alert(sample, inv_matches={sample[0]["title"]: ["Pairs with your owned DDR4 RAM"]})
        print("Test email sent!" if ok else "Set ALERT_EMAIL_USER and ALERT_EMAIL_APP_PASSWORD in .env first.")
        return

    def run_once():
        listings, errors = scanner.scan_all()
        if errors:
            print("Scan warnings:", errors)
        res = check_and_send_alerts(listings)
        print(f"Alerts check: configured={res['configured']}, candidates={res['candidates']}, sent={res['sent']}")

    run_once()
    if args.watch and not args.once:
        interval = max(60, int(config.ALERT_POLL_MINUTES * 60))
        while True:
            time.sleep(interval)
            run_once()


if __name__ == "__main__":
    main()
