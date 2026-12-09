import json
import math
import os
import threading
import time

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
    return {
        "mobo_cap": config.MOBO_BUILD_CAP_ENABLED,
        "mobo_max": config.MOBO_MAX_BUILD_VALUE,
        "mobo_ratio": config.MOBO_CPU_RATIO_CAP,
        "mobo_floor": config.MOBO_MIN_WORKING_FLOOR,
        "bin_discount": config.ACTIVE_BIN_DISCOUNT,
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


def get_cached_only():
    """Return existing memory or disk scan cache immediately without hitting eBay."""
    with SCAN_LOCK:
        if SCAN_CACHE["result"] is not None:
            return SCAN_CACHE["result"], SCAN_CACHE["at"]
        loaded = _load_disk_scan_cache()
        if loaded is not None:
            SCAN_CACHE["result"], SCAN_CACHE["at"] = loaded
            return loaded
        return None, 0.0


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
            return (listings, errors, reports), scanned_at
        return SCAN_CACHE["result"], SCAN_CACHE["at"]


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


@app.route("/")
def index():
    return render_template("desk.html", sales_tax_rate=config.SALES_TAX_RATE * 100,
                           tax_on_shipping=config.TAX_ON_SHIPPING)


@app.route("/scanner")
def scanner_page():
    return render_template("index.html")


@app.route("/api/deals")
def api_deals():
    refresh = request.args.get("refresh") == "1"
    cached_only = request.args.get("cached") == "1"
    if cached_only and not refresh:
        res, at = get_cached_only()
        if res is not None:
            listings, errors, reports = res
            stale = (time.time() - at) >= config.SCAN_CACHE_SECONDS
            return jsonify({
                "listings": listings,
                "errors": errors,
                "scanned_at": at,
                "min_profit": config.MIN_PROFIT,
                "searches": [s["name"] for s in config.SEARCHES],
                "coverage": reports,
                "cached": True,
                "stale": stale,
            })
    (listings, errors, reports), at = cached_scan(refresh)
    return jsonify({
        "listings": listings,  # every scanned listing, sorted by profit (highest first)
        "errors": errors,
        "scanned_at": at,
        "min_profit": config.MIN_PROFIT,
        "searches": [s["name"] for s in config.SEARCHES],
        "coverage": reports,
        "cached": False,
        "stale": False,
    })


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


@app.route("/api/inventory", methods=["GET", "POST"])
def api_inventory():
    if request.method == "GET":
        items = inventory.load_inventory()
        return jsonify({
            "items": items,
            "summary": inventory.summarize_inventory(items),
            "builds": inventory.suggest_builds(items),
        })
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        created = inventory.add_item(body)
        items = inventory.load_inventory()
        return jsonify({
            "item": created,
            "items": items,
            "summary": inventory.summarize_inventory(items),
            "builds": inventory.suggest_builds(items),
        }), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/inventory/<item_id>", methods=["PUT", "DELETE"])
def api_inventory_item(item_id):
    if request.method == "DELETE":
        if not inventory.delete_item(item_id):
            return jsonify({"error": "Inventory item not found."}), 404
        items = inventory.load_inventory()
        return jsonify({
            "items": items,
            "summary": inventory.summarize_inventory(items),
            "builds": inventory.suggest_builds(items),
        })
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        updated = inventory.update_item(item_id, body)
        if not updated:
            return jsonify({"error": "Inventory item not found."}), 404
        items = inventory.load_inventory()
        return jsonify({
            "item": updated,
            "items": items,
            "summary": inventory.summarize_inventory(items),
            "builds": inventory.suggest_builds(items),
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/inventory/recommendations")
def api_inventory_recommendations():
    items = inventory.load_inventory()
    cached = SCAN_CACHE.get("result")
    listings = cached[0] if cached else []
    if not listings and request.args.get("scan") == "1":
        (listings, _, _), _ = cached_scan(refresh=False)
    return jsonify({
        "builds": inventory.suggest_builds(items),
        "purchases": inventory.suggest_purchases(items, listings),
        "scan_loaded": bool(listings),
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
    """Mark a scanner listing as bought and move its identified parts into /inventory."""
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    item_id = str(body.get("item_id") or "").strip()
    if not item_id:
        return jsonify({"error": "Missing item_id."}), 400
    title = str(body.get("title") or "").strip()
    total_paid = float(body.get("landed_cost") or body.get("price") or 0.0)
    parts = body.get("parts") or []
    total_val = sum(float(p.get("value") or 0) for p in parts)
    added_ids = []
    if parts:
        for p in parts:
            cat = p.get("part") if p.get("part") in inventory.CATEGORIES else "cpu"
            share = (float(p.get("value") or 0) / total_val) if total_val > 0 else (1.0 / len(parts))
            qty = max(1, int(p.get("quantity") or 1))
            unit_cost = round((total_paid * share) / qty, 2)
            created = inventory.add_item({
                "category": cat,
                "name": str(p.get("model") or title or "Purchased Part")[:180],
                "quantity": qty,
                "unit_cost": unit_cost,
                "notes": f"Bought from eBay item {item_id}",
            })
            added_ids.append(created["id"])
    elif title:
        created = inventory.add_item({
            "category": "cpu",
            "name": title[:180],
            "quantity": 1,
            "unit_cost": round(total_paid, 2),
            "notes": f"Bought from eBay item {item_id}",
        })
        added_ids.append(created["id"])
    state = triage.mark_bought(item_id, price=total_paid, title=title, inventory_ids=added_ids)
    return jsonify({"triage": state, "added_inventory_ids": added_ids})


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
    outcome = alerts.check_and_send_alerts(listings)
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
        return jsonify({"build": created, "builds": builds, "summary": inventory.summarize_builds(builds)}), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/builds/<build_id>", methods=["PUT", "DELETE"])
def api_build_item(build_id):
    if request.method == "DELETE":
        if not inventory.delete_build(build_id):
            return jsonify({"error": "Build not found."}), 404
        builds = inventory.load_builds()
        return jsonify({"builds": builds, "summary": inventory.summarize_builds(builds)})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    try:
        updated = inventory.update_build(build_id, body)
        if not updated:
            return jsonify({"error": "Build not found."}), 404
        builds = inventory.load_builds()
        return jsonify({"build": updated, "builds": builds, "summary": inventory.summarize_builds(builds)})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


if __name__ == "__main__":
    if os.getenv("ENABLE_BACKGROUND_POLLER") == "1":
        alerts.start_background_poller(cached_scan)
    # FLASK_DEBUG=1 turns on auto-reload and the in-browser debugger. Keep it off on shared networks.
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
