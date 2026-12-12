"""
Talks to eBay's official APIs. No scraping.

- get_ebay_oauth_token(): app token from EBAY_CLIENT_ID / EBAY_CLIENT_SECRET (set in .env)
- search_listings(category_id): newest listings in a category, from the Browse API
- get_details(item_id): one listing's item specifics and description, cached in data/details_cache.json
"""

import base64
from contextlib import closing
import html
import json
import math
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone, timedelta

import requests

import config

BROWSE_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_URL = "https://api.ebay.com/buy/browse/v1/item/get_item_by_legacy_id"
TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"

# eBay condition IDs: new, open box, refurbished grades, used. Leaves out 7000 "For parts or not working".
CONDITION_IDS = "1000|1500|2000|2010|2020|2030|2500|3000"

TOKEN_CACHE = {"token": None, "expires_at": None}
API_USAGE = {"day": "", "calls": 0}
API_USAGE_LOCK = threading.Lock()
USAGE_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "bin_cache.db")


def _usage_persistence_enabled():
    if os.environ.get("DISABLE_DISK_SCAN_CACHE"):
        return False
    return "api.ebay.com" in BROWSE_URL


def _usage_connect(db_path=USAGE_DB):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS api_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL)"
    )
    return conn


def _read_persisted_usage(today, db_path=USAGE_DB):
    if not _usage_persistence_enabled() or not os.path.exists(db_path):
        return None
    try:
        with closing(_usage_connect(db_path)) as conn:
            row = conn.execute("SELECT calls FROM api_usage WHERE day = ?", (today,)).fetchone()
            return int(row[0]) if row else 0
    except sqlite3.Error:
        return None


def _increment_persisted_usage(today, db_path=USAGE_DB):
    if not _usage_persistence_enabled():
        return None
    try:
        with closing(_usage_connect(db_path)) as conn:
            conn.execute(
                "INSERT INTO api_usage(day, calls) VALUES(?, 1) "
                "ON CONFLICT(day) DO UPDATE SET calls = calls + 1",
                (today,),
            )
            row = conn.execute("SELECT calls FROM api_usage WHERE day = ?", (today,)).fetchone()
            conn.commit()
            return int(row[0]) if row else None
    except sqlite3.Error:
        return None


def record_api_call():
    """Track daily Browse API call count (persisted across restarts and processes)."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with API_USAGE_LOCK:
        persisted = _increment_persisted_usage(today)
        if persisted is not None:
            API_USAGE["day"] = today
            API_USAGE["calls"] = persisted
            return persisted
        if API_USAGE["day"] != today:
            API_USAGE["day"] = today
            API_USAGE["calls"] = 0
        API_USAGE["calls"] += 1
        return API_USAGE["calls"]


def get_api_usage():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    limit = getattr(config, "EBAY_DAILY_CALL_BUDGET", 4500)
    with API_USAGE_LOCK:
        persisted = _read_persisted_usage(today)
        if persisted is not None:
            API_USAGE["day"] = today
            API_USAGE["calls"] = persisted
            calls = persisted
        elif API_USAGE["day"] != today:
            calls = 0
        else:
            calls = API_USAGE["calls"]
        return {
            "day": today,
            "calls": calls,
            "daily_limit": limit,
            "remaining": max(0, limit - calls),
        }


def budget_exhausted(reserve=0):
    """True if daily Browse API calls have reached (daily_limit - reserve)."""
    usage = get_api_usage()
    return usage["calls"] >= max(0, usage["daily_limit"] - reserve)
RETRY_STATUSES = {429, 500, 502, 503, 504}
_ORIG_REQUEST = requests.request
_THREAD_LOCAL = threading.local()


def _http_request(method, url, **kwargs):
    """Reuse per-thread HTTP keep-alive connections unless requests.request is mocked in tests."""
    if requests.request is not _ORIG_REQUEST:
        return requests.request(method, url, **kwargs)
    session = getattr(_THREAD_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        _THREAD_LOCAL.session = session
    return session.request(method, url, **kwargs)


def request_with_retry(method, url, max_attempts=3, delay=3, **kwargs):
    """Retry network errors, rate limits, and transient server errors."""
    response = None
    is_browse = "/buy/browse/" in str(url)
    for attempt in range(max_attempts):
        wait = delay
        if is_browse:
            record_api_call()
        try:
            response = _http_request(method, url, timeout=20, **kwargs)
        except requests.RequestException as e:
            reason = str(e)
        else:
            if response.status_code not in RETRY_STATUSES:
                return response
            reason = f"got {response.status_code} from {url}"
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "").strip()
                if retry_after.isdecimal():
                    wait = min(int(retry_after), 10)
        if attempt == max_attempts - 1:
            print(f"Attempt {attempt + 1}: {reason}")
            break
        print(f"Attempt {attempt + 1}: {reason}, retrying in {wait}s")
        time.sleep(wait)
        delay *= 2
    if response is None:
        raise Exception(f"No response from {url} after {max_attempts} attempts")
    return response


def get_ebay_oauth_token():
    now = datetime.now(timezone.utc)
    if TOKEN_CACHE["token"] and now < TOKEN_CACHE["expires_at"]:
        return TOKEN_CACHE["token"]
    client_id = os.getenv("EBAY_CLIENT_ID")
    client_secret = os.getenv("EBAY_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise Exception("EBAY_CLIENT_ID and EBAY_CLIENT_SECRET are missing. Add them to your .env file.")
    credentials = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    response = request_with_retry(
        "POST", TOKEN_URL,
        headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"},
        data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
    )
    if response.status_code == 401:
        raise Exception(
            "eBay rejected the keys (401). In .env, EBAY_CLIENT_ID must be the Production App ID "
            "(looks like Name-AppName-PRD-xxxxxxxx-xxxxxxxx), not the Dev ID, and EBAY_CLIENT_SECRET "
            "must be the Cert ID (starts with PRD-). If both are right, check that your Production "
            "keyset is enabled at https://developer.ebay.com/my/keys.")
    if response.status_code != 200:
        raise Exception(f"Error getting eBay token: {response.status_code} {response.text}")
    body = response.json()
    TOKEN_CACHE["token"] = body["access_token"]
    # Refresh a minute early so a token never expires mid-request.
    TOKEN_CACHE["expires_at"] = now + timedelta(seconds=int(body.get("expires_in", 7200)) - 60)
    return TOKEN_CACHE["token"]


def api_headers():
    headers = {
        "Authorization": f"Bearer {get_ebay_oauth_token()}",
        "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
    }
    if config.BUYER_ZIP:
        # Lets eBay calculate real shipping costs to you.
        headers["X-EBAY-C-ENDUSERCTX"] = f"contextualLocation=country%3DUS%2Czip%3D{config.BUYER_ZIP}"
    return headers


def format_time_ago(created):
    seconds = (datetime.now(timezone.utc) - created).total_seconds()
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} hr ago"
    return f"{int(seconds // 86400)} days ago"


def get_shipping(item):
    """Cheapest shipping option, or None if eBay didn't give a cost."""
    costs = []
    for option in item.get("shippingOptions", []):
        cost = option.get("shippingCost", {}).get("value")
        if cost is not None:
            try:
                cost = float(cost)
            except (TypeError, ValueError):
                continue
            if math.isfinite(cost) and cost >= 0:
                costs.append(cost)
    return min(costs) if costs else None


def listing_image(item):
    """The listing's main photo as an https URL, or "" when eBay sent none."""
    images = [item.get("image")] + list(item.get("thumbnailImages") or [])
    for image in images:
        url = image.get("imageUrl") if isinstance(image, dict) else None
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return ""


def parse_item(item):
    money = item.get("price")
    if not isinstance(money, dict) or money.get("currency", "USD") != "USD":
        raise ValueError("eBay did not supply a USD purchase price. Enter a confirmed price manually.")
    try:
        price = float(money.get("value"))
    except (TypeError, ValueError):
        raise ValueError("eBay did not supply a purchase price. Enter a confirmed price manually.")
    if not math.isfinite(price) or price < 0:
        raise ValueError("eBay returned an invalid purchase price. Enter a confirmed price manually.")
    created_str = item.get("itemCreationDate", "")
    created = datetime.fromisoformat(created_str.replace("Z", "+00:00")) if created_str else None
    item_id = item.get("legacyItemId") or (item.get("itemId", "").split("|") + ["", ""])[1]
    buying_options = [str(o).upper() for o in (item.get("buyingOptions") or [])]
    return {
        "image_url": listing_image(item),
        "item_id": item_id,
        "title": item.get("title", ""),
        "price": price,
        "shipping": get_shipping(item),
        "condition": item.get("condition", "Not specified"),
        "listing_url": item.get("itemWebUrl", ""),
        "best_offer": "BEST_OFFER" in buying_options,
        "buying_options": buying_options,
        "condition_id": str(item.get("conditionId") or ""),
        # A multi-variation listing's summary price can belong to another variation.
        "item_group": bool(item.get("itemGroupHref") or item.get("itemGroupType") or item.get("primaryItemGroup")),
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "created": created_str,
        "created_dt": created,
        "post_date": format_time_ago(created) if created else "N/A",
    }


def get_item(link_or_number):
    """
    One listing, from an eBay link (https://www.ebay.com/itm/123456789012) or a bare item number.
    Uses the Browse API getItemByLegacyId call.
    """
    m = re.search(r"/itm/(?:[^/?#]+/)?(\d{9,15})", link_or_number) or re.fullmatch(r"\s*(\d{9,15})\s*", link_or_number)
    if not m:
        raise ValueError("That doesn't look like an eBay listing link or item number.")
    params = {"legacy_item_id": m[1]}
    response = request_with_retry("GET", ITEM_URL, headers=api_headers(), params=params)
    if response.status_code == 401:
        TOKEN_CACHE["token"] = None
        response = request_with_retry("GET", ITEM_URL, headers=api_headers(), params=params)
    if response.status_code == 404:
        raise ValueError("eBay couldn't find that listing. It may have ended.")
    if response.status_code != 200:
        errors = response.json().get("errors", []) if response.text.startswith("{") else []
        if any(e.get("errorId") == 11006 for e in errors):
            raise ValueError("That listing has several variations (options). Enter its title and price by hand instead.")
        raise Exception(f"Browse API error {response.status_code}: {response.text[:300]}")
    item = response.json()
    listing = parse_item(item)
    listing.pop("created_dt")
    listing["specifics"] = specifics_lines(item.get("localizedAspects", []))
    listing["description"] = html_to_lines(item.get("description") or item.get("shortDescription") or "")
    listing["condition_description"] = html.unescape(str(item.get("conditionDescription") or "")).strip()
    listing["availability"] = availability(item)
    return listing


def availability(item):
    """eBay's availability status for the buyer ("IN_STOCK", "OUT_OF_STOCK", ...), or "" when not given."""
    for entry in item.get("estimatedAvailabilities") or []:
        status = entry.get("estimatedAvailabilityStatus") if isinstance(entry, dict) else None
        if status:
            return str(status).upper()
    return ""


# Item specifics and descriptions fetched during scans, by item number. A listing's description rarely
# changes, so each one costs 1 API call the first time it's scanned and nothing on later refreshes.
# The cache is saved to data/details_cache.json, so restarting app.py doesn't fetch everything again.
DETAILS_CACHE_HOURS = 12
DETAILS_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "details_cache.json")


def fresh(entries):
    """Only the cache entries younger than DETAILS_CACHE_HOURS."""
    cutoff = time.time() - DETAILS_CACHE_HOURS * 3600
    return {k: v for k, v in entries.items() if v[0] > cutoff}


def load_details_cache():
    try:
        with open(DETAILS_CACHE_FILE, encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError):  # no file yet, or a broken one
        return {}
    if not isinstance(entries, dict):
        return {}
    # Keep only [timestamp, {...}] entries, so a damaged file can't stop app.py from starting.
    return fresh({k: v for k, v in entries.items()
                  if isinstance(v, list) and len(v) == 2 and isinstance(v[0], (int, float))
                  and isinstance(v[1], dict)})


DETAILS_CACHE = load_details_cache()
DETAILS_LOCK = threading.Lock()  # scans fetch details from several threads at once


def save_details_cache():
    """Write the cache to disk. scan_all() calls this after each scan."""
    with DETAILS_LOCK:
        for key in DETAILS_CACHE.keys() - fresh(DETAILS_CACHE).keys():
            del DETAILS_CACHE[key]  # drop stale entries so memory doesn't grow forever
        entries = dict(DETAILS_CACHE)
    # Write a temporary file first, so a failed save leaves the previous cache intact.
    tmp = DETAILS_CACHE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        os.replace(tmp, DETAILS_CACHE_FILE)
    except OSError as e:
        print(f"Couldn't save {DETAILS_CACHE_FILE}: {e}")
        try:
            os.remove(tmp)
        except OSError:
            pass


def get_details(item_id):
    """{"specifics": [...], "description": [...]} for one listing, cached. Empty lists if it can't be loaded."""
    cached = DETAILS_CACHE.get(item_id)
    if cached and time.time() - cached[0] < DETAILS_CACHE_HOURS * 3600:
        return cached[1]
    try:
        item = get_item(item_id)
        details = {"specifics": item["specifics"], "description": item["description"]}
        # Seller condition notes and the item's condition, for the deal decision. Only when eBay sent them,
        # so an empty value never overwrites what the search summary said.
        for key in ("condition_description", "condition_id", "condition", "buying_options", "item_group"):
            if item.get(key):
                details[key] = item[key]
    except Exception as e:
        print(f"Couldn't load details for {item_id}: {e}")
        return {"specifics": [], "description": []}  # not cached, so the next scan tries again
    with DETAILS_LOCK:
        DETAILS_CACHE[item_id] = (time.time(), details)
    return details


def specifics_lines(aspects):
    """Item specifics as "Name: value" lines, plus a few combined lines the part finders can read."""
    values = {a.get("name", ""): a.get("value", "") for a in aspects}
    lines = [f"{name}: {value}" for name, value in values.items()]
    # "Motherboard Brand: MSI" + "Model: H410M-A PRO" -> "MSI H410M-A PRO"
    brand, model = values.get("Motherboard Brand", ""), values.get("Model", "")
    if brand and model:
        lines.insert(0, model if brand.lower() in model.lower() else f"{brand} {model}")
    # Desktops: "RAM Size: 16 GB" + "Memory Type: DDR4" -> "16 GB DDR4"
    if values.get("RAM Size") and values.get("Memory Type"):
        lines.insert(0, f"{values['RAM Size']} {values['Memory Type']}")
    return lines


def html_to_lines(html_text):
    """The listing description as plain text lines."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html_text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d|td)>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.split("\n")]
    return [line for line in lines if line][:300]


def search_listings(category_id, *, age_hours=None, paginate=False, report=None,
                    q=None, min_price=None, max_price=None, limit=None, max_pages=None, budget_reserve=None):
    """Active fixed-price listings. Paginated searches cover the requested start-date window.

    eBay caps each search at 10,000 results; report incomplete coverage rather than claiming all.
    max_pages: stop after this many pages. budget_reserve: stop paging when fewer daily calls remain.
    Either stop marks the report incomplete and sets report["stop_reason"] ("page_limit", "daily_budget",
    "result_cap", "api_error", "pagination_error"); a search that saw its whole window has stop_reason "".
    """
    age_hours = config.MAX_LISTING_AGE_HOURS if age_hours is None else age_hours
    end = datetime.now(timezone.utc)
    cutoff = end - timedelta(hours=age_hours)
    report = report if report is not None else {}
    report.update(category_id=category_id, age_hours=age_hours, pages=0, fetched=0, invalid_listings=0,
                  complete=False, date_unknown=0, warnings=[], stop_reason="", coverage_note="", q=q or "",
                  since=cutoff.isoformat(), through=end.isoformat())
    filters = [
        "buyingOptions:{FIXED_PRICE}",   # auctions show the current bid, not the final price
        f"conditionIds:{{{CONDITION_IDS}}}",
        f"itemLocationCountry:{config.ITEM_LOCATION_COUNTRY}",
    ]
    if min_price is not None or max_price is not None:
        lo = "" if min_price is None else f"{float(min_price):.0f}"
        hi = "" if max_price is None else f"{float(max_price):.0f}"
        filters.append(f"price:[{lo}..{hi}]")
        filters.append("priceCurrency:USD")
    if paginate:
        start_date = cutoff.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        # A fixed upper bound becomes invalid on later pages. Bound it locally instead.
        filters.append(f"itemStartDate:[{start_date}]")
    page_size = limit or (config.COMBO_PAGE_SIZE if paginate else config.LISTINGS_PER_SEARCH)
    params = {
        "category_ids": category_id,
        "filter": ",".join(filters),
        "sort": "newlyListed",
        "limit": page_size,
    }
    if q:
        params["q"] = q
    listings, seen = [], set()
    offset = 0
    while True:
        params = {**params, "offset": offset}
        try:
            response = request_with_retry("GET", BROWSE_URL, headers=api_headers(), params=params)
            if response.status_code == 401:
                TOKEN_CACHE["token"] = None
                response = request_with_retry("GET", BROWSE_URL, headers=api_headers(), params=params)
            if response.status_code != 200:
                raise Exception(f"Browse API error {response.status_code}: {response.text[:300]}")
            body = response.json()
        except Exception as exc:
            if not listings:
                raise
            report["warnings"].append(f"Search stopped at offset {offset}: {exc}")
            report["stop_reason"] = "api_error"
            break
        report["pages"] += 1
        report["total"] = body.get("total", 0)
        for warning in body.get("warnings", []):
            message = warning.get("message", "eBay returned a search warning.")
            if message not in report["warnings"]:
                report["warnings"].append(message)
        items = body.get("itemSummaries", [])
        report["fetched"] += len(items)
        new_ids = 0
        for item in items:
            key = item.get("itemId") or item.get("legacyItemId")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            new_ids += 1
            try:
                listing = parse_item(item)
            except ValueError:
                report["invalid_listings"] += 1
                continue
            created = listing.pop("created_dt")
            if created and (created < cutoff or created > end):
                continue
            if not created:
                report["date_unknown"] += 1
            listings.append(listing)
        if not paginate:
            report["complete"] = not body.get("next") and body.get("total", len(items)) <= page_size
            if not report["complete"]:
                report["stop_reason"] = "page_limit"
            break
        if not body.get("next"):
            if body.get("total", 0) > offset + len(items):
                report["warnings"].append("eBay ended pagination before its reported total. Coverage is incomplete.")
                report["stop_reason"] = "pagination_error"
            report["complete"] = not report["warnings"]
            break
        if not items or not new_ids:
            report["warnings"].append("eBay repeated a page or returned an empty page before the search ended.")
            report["stop_reason"] = "pagination_error"
            break
        offset += page_size
        if offset >= 10000:
            report["warnings"].append("Reached eBay's 10,000-result search limit. Coverage is incomplete.")
            report["stop_reason"] = "result_cap"
            break
        if max_pages is not None and report["pages"] >= max_pages:
            # Partial coverage, not an error: the report says so and the scan keeps going.
            report["coverage_note"] = (f"Stopped after {report['pages']} page(s), the page limit for this search. "
                                       f"About {max(0, body.get('total', 0) - offset)} older results in the window not read.")
            report["stop_reason"] = "page_limit"
            break
        if budget_reserve is not None and budget_exhausted(reserve=budget_reserve):
            report["warnings"].append("Stopped paging to keep the daily eBay API reserve. Coverage is incomplete.")
            report["stop_reason"] = "daily_budget"
            break
    print(f"Category {category_id}: {len(listings)} listings, {report['pages']} pages, last {age_hours} hours")
    return listings


def search_ending_auctions(category_id, keywords="", minutes=90, limit=30):
    """Fetch active US auctions ending within `minutes` sorted by endingSoonest."""
    end_limit = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    filters = [
        "buyingOptions:{AUCTION}",
        f"conditionIds:{{{CONDITION_IDS}}}",
        f"itemLocationCountry:{config.ITEM_LOCATION_COUNTRY}",
        f"itemEndDate:[..{end_limit}]",
    ]
    params = {
        "category_ids": category_id,
        "filter": ",".join(filters),
        "sort": "endingSoonest",
        "limit": limit,
    }
    if keywords:
        params["q"] = keywords
    response = request_with_retry("GET", BROWSE_URL, headers=api_headers(), params=params)
    if response.status_code != 200:
        raise Exception(f"eBay auction search error: {response.status_code} {response.text}")
    items = response.json().get("itemSummaries", [])
    listings = []
    for item in items:
        try:
            # Auctions must use currentBidPrice whenever present (even if a BIN price also exists).
            if isinstance(item.get("currentBidPrice"), dict):
                item = {**item, "price": item["currentBidPrice"]}
            parsed = parse_item(item)
            parsed.pop("created_dt", None)
            parsed["end_date"] = item.get("itemEndDate", "")
            parsed["bid_count"] = item.get("bidCount", 0)
            parsed["buying_option"] = "AUCTION"
            listings.append(parsed)
        except ValueError:
            continue
    return listings
