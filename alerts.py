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


def build_discord_embed(deal, inv_reasons=None):
    landed = round((deal.get("price") or 0) + (deal.get("shipping") or 0) + (deal.get("tax") or 0), 2)
    profit = round(deal.get("profit") or 0, 2)
    pv = round(deal.get("parts_value") or 0, 2)
    parts_lines = [
        f"- **{p['model']}** (${p['value']:.2f}, {p['confidence']} {p['kind']})"
        for p in (deal.get("parts") or [])
    ]
    desc = "\n".join(parts_lines) if parts_lines else "See listing for part details."
    if inv_reasons:
        desc += "\n\n**Inventory match:** " + "; ".join(inv_reasons)
    return {
        "title": f"[{deal.get('search', 'Deal')}] {deal.get('title', 'Listing')[:180]}",
        "url": deal.get("listing_url") or None,
        "description": desc[:2000],
        "color": 0x10B981 if profit >= config.MIN_PROFIT else 0xF59E0B,
        "fields": [
            {"name": "Landed Cost", "value": f"${landed:.2f}", "inline": True},
            {"name": "Strict Value", "value": f"${pv:.2f}", "inline": True},
            {"name": "Est. Spread", "value": f"+${profit:.2f}", "inline": True},
        ],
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
        msg["Subject"] = f"[PC Deal Desk] +${d.get('profit', 0):.2f} · {(d.get('title') or 'Deal')[:90]}"
    else:
        top = max(d.get("profit", 0) for d in deals)
        msg["Subject"] = f"[PC Deal Desk] {len(deals)} new deals (top +${top:.2f})"

    plain_lines = []
    html_cards = []
    for d in deals:
        landed = round((d.get("price") or 0) + (d.get("shipping") or 0) + (d.get("tax") or 0), 2)
        pv = round(d.get("parts_value") or 0, 2)
        profit = round(d.get("profit") or 0, 2)
        title = d.get("title") or "Listing"
        url = d.get("listing_url") or ""
        reasons = inv_matches.get(title) or []
        parts = d.get("parts") or []

        plain_lines.append(f"{title}")
        plain_lines.append(f"  Landed: ${landed:.2f} | Strict Value: ${pv:.2f} | Spread: +${profit:.2f}")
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
        html_cards.append(
            f"<div style='background:#111715;border:1px solid #24302b;border-radius:12px;padding:18px;margin-bottom:16px;'>"
            f"<div style='font-size:12px;color:#94a39c;margin-bottom:4px;'>{html.escape(str(d.get('search', 'Deal')))} · {html.escape(str(d.get('condition', 'Used')))}</div>"
            f"<h2 style='margin:0 0 10px;font-size:16px;color:#f3f6f4;'>{html.escape(title)}</h2>"
            f"<div style='font-family:monospace;font-size:14px;color:#f3f6f4;margin-bottom:10px;'>"
            f"Landed: <strong>${landed:.2f}</strong> &nbsp;|&nbsp; Strict Value: <strong>${pv:.2f}</strong> &nbsp;|&nbsp; "
            f"Spread: <strong style='color:#34d399;'>+${profit:.2f}</strong></div>"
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


def filter_alert_candidates(listings, min_profit=None, flip_only=True, sent_map=None, triage_state=None):
    """Return new, un-alerted, non-dismissed deals worth pinging Discord about."""
    floor = config.ALERT_MIN_PROFIT if min_profit is None else min_profit
    sent = sent_map if sent_map is not None else load_sent()
    tri = triage_state if triage_state is not None else triage.load_triage()

    candidates = []
    for d in listings:
        if d.get("profit", 0) < floor:
            continue
        if flip_only and not d.get("flip_ready", True):
            continue
        iid = d.get("item_id") or d.get("listing_url") or d.get("title")
        if triage.is_hidden(iid, d.get("price", 0), tri):
            continue
        prev = sent.get(iid)
        if prev is not None and float(prev.get("price", 0)) <= float(d.get("price", 0)) + 0.01:
            continue  # already alerted at this price or lower
        candidates.append(d)
    return candidates


def check_and_send_alerts(listings, webhook_url=None, sent_path=ALERTS_FILE, triage_path=triage.TRIAGE_FILE):
    """Filter listings and send Gmail (and/or Discord) notifications for new flip-ready deals."""
    discord_url = webhook_url if webhook_url is not None else os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    gmail_ready = bool(os.environ.get("ALERT_EMAIL_USER", "").strip() and os.environ.get("ALERT_EMAIL_APP_PASSWORD", "").strip())

    sent = load_sent(sent_path)
    tri = triage.load_triage(triage_path)
    candidates = filter_alert_candidates(listings, sent_map=sent, triage_state=tri)

    inv_items = inventory.load_inventory()
    inv_matches = {
        m["title"]: m["reasons"]
        for m in inventory.suggest_purchases(inv_items, candidates, limit=50)
    }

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
            embed = build_discord_embed(deal, inv_reasons=inv_matches.get(deal.get("title")))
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


def start_background_poller(scan_fn):
    """Start a daemon thread that polls eBay every ALERT_POLL_MINUTES and fires Discord alerts."""
    global _POLLER_STARTED
    if _POLLER_STARTED:
        return False
    _POLLER_STARTED = True

    def _loop():
        interval = max(60, int(config.ALERT_POLL_MINUTES * 60))
        while True:
            time.sleep(interval)
            try:
                (listings, errors, _), _ = scan_fn(refresh=True)
                if not errors and listings:
                    check_and_send_alerts(listings)
            except Exception:
                pass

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
