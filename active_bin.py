"""
Strict Active Buy-It-Now (BIN) pricing engine using eBay's official Browse API.

Algorithm (strict / conservative by design):
  1. Query eBay Browse API for active Fixed-Price, Used/Refurbished US listings
     for the exact part model in its proper category, sorted by price ascending.
  2. Filter out junk (for parts, broken, untested, bent pins, box/shield only),
     combos/bundles/lots (except normal RAM kit counts), and non-matching titles
     where key model tokens are missing or a wrong variant suffix (e.g. Ti, F, K)
     appears.
  3. Compute landed total (price + shipping) for each clean listing.
  4. If >= 5 clean listings exist, trim the single lowest listing to guard against
     a mislisted or broken outlier.
  5. Take the lowest ACTIVE_BIN_TOP_N (default 6) remaining totals and compute
     the conservative floor (lower-third / 33rd percentile of that bucket).
  6. Apply ACTIVE_BIN_DISCOUNT (default 15%) to convert asking BIN floor into a
     safe used market value.
  7. Cache results in data/bin_cache.db for ACTIVE_BIN_TTL_DAYS (default 7 days).
"""

from contextlib import closing
import json
import os
import re
import sqlite3
import threading
import time

import config
import ebay_api

CACHE_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "bin_cache.db")
_DB_LOCK = threading.Lock()
_MEM_CACHE = {}  # abs_db_path -> {"mtime": float, "rows": {(part, model): record}}
MISS_TTL_SECONDS = 24 * 3600

PART_CATEGORIES = {
    "cpu": "164",
    "mobo": "1244",
    "ram": "170083",
    "gpu": "27386",
}

# Used / Open-Box / Refurbished conditions (excludes 1000 Brand New and 7000 For Parts).
USED_CONDITION_IDS = "1500|2000|2010|2020|2030|2500|3000"

JUNK_RE = re.compile(
    r"for parts|not working|broken|bent pin|missing pin|damaged|as[- ]is|untested|"
    r"read desc|box only|empty box|cooler only|fan only|heatsink only|no cpu|"
    r"shield only|i/?o shield|backplate only|no post|won'?t post|parts only|repair|"
    r"defective|faulty|dead|artifact|waterblock only|shroud only|pcb only|"
    r"no display|no signal|no video|black screen|cracked|water damage|liquid damage|"
    r"shorted|burned|burnt|missing fan|no fan|"
    r"engineering sample|\bES\b|\bQS\b|laptop|notebook|chromebook",
    re.IGNORECASE,
)

COMBO_RE = re.compile(
    r"\bcombo\b|\bbundle\b|w/\s*(?:cpu|ram|mobo|motherboard|cooler)|"
    r"with\s*(?:cpu|ram|mobo|motherboard)|\+\s*(?:cpu|ram|i[3579]|ryzen)|"
    r"\blot\s*(?:of\s*)?\d+|\b\d+\s*(?:pcs|pieces|pack)\b",
    re.IGNORECASE,
)

SERVER_RAM_RE = re.compile(
    r"\becc\b|\breg(?:istered)?\b|\brdimm\b|\blrdimm\b|\bserver\b|\bworkstation\b|\bxeon\b|"
    r"\bso[\s-]*dimm\b|small[\s-]+outline|260[\s-]*pin|262[\s-]*pin|204[\s-]*pin|"
    r"\blaptop\b|\bnotebook\b|\bmacbook\b|\bpc[345]l?-\d+[a-z]*r\b",
    re.IGNORECASE,
)

# Variant suffixes that materially change value if present in title but not in model (or vice versa).
VARIANT_SUFFIXES = ("TI", "SUPER", "XT", "XTX", "X3D", "KS", "KF", "K", "F", "X", "G")


def _connect(db_path=CACHE_DB):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bin_comps (
            part TEXT NOT NULL,
            model TEXT NOT NULL,
            value REAL NOT NULL,
            raw_floor REAL NOT NULL,
            sample_count INTEGER NOT NULL,
            confidence TEXT NOT NULL,
            discount REAL NOT NULL,
            fetched_at REAL NOT NULL,
            samples_json TEXT NOT NULL,
            PRIMARY KEY (part, model)
        )
        """
    )
    return conn


def _load_mem_cache(db_path):
    """Load all rows from db_path into memory, reloading only when the DB file changes."""
    abs_path = os.path.abspath(db_path)
    if not os.path.exists(abs_path):
        _MEM_CACHE.pop(abs_path, None)
        return {}
    try:
        mtime = os.path.getmtime(abs_path)
    except OSError:
        return {}
    cached = _MEM_CACHE.get(abs_path)
    if cached is not None and cached["mtime"] == mtime:
        return cached["rows"]
    rows = {}
    try:
        with closing(_connect(abs_path)) as conn:
            for row in conn.execute(
                "SELECT part, model, value, raw_floor, sample_count, confidence, discount, fetched_at, samples_json "
                "FROM bin_comps"
            ):
                part, model, value, raw_floor, sample_count, confidence, discount, fetched_at, samples_json = row
                rows[(part, model)] = {
                    "value": value,
                    "raw_floor": raw_floor,
                    "sales": sample_count,
                    "confidence": confidence,
                    "kind": "active_bin",
                    "discount": discount,
                    "fetched_at": fetched_at,
                    "priced_as": model,
                    "samples": json.loads(samples_json),
                }
    except sqlite3.Error:
        return {}
    _MEM_CACHE[abs_path] = {"mtime": mtime, "rows": rows}
    return rows


def get_cached(part, model, db_path=CACHE_DB, ttl_days=None, include_miss=False):
    """Return cached active BIN estimate if present and fresh, else None."""
    ttl = (config.ACTIVE_BIN_TTL_DAYS if ttl_days is None else ttl_days) * 86400
    with _DB_LOCK:
        rows = _load_mem_cache(db_path)
        rec = rows.get((part, model))
    if not rec:
        return None
    age = time.time() - rec["fetched_at"]
    if rec["value"] < 0:
        if include_miss and age <= MISS_TTL_SECONDS:
            return dict(rec)
        return None
    if ttl > 0 and age > ttl:
        return None
    return dict(rec)


def is_cached_or_missed(part, model, db_path=CACHE_DB, ttl_days=None):
    """True if a fresh BIN value OR a fresh negative-cache miss exists for (part, model)."""
    return get_cached(part, model, db_path=db_path, ttl_days=ttl_days, include_miss=True) is not None


def save_cached(part, model, record, db_path=CACHE_DB):
    abs_path = os.path.abspath(db_path)
    with _DB_LOCK:
        with closing(_connect(abs_path)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO bin_comps
                (part, model, value, raw_floor, sample_count, confidence, discount, fetched_at, samples_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    part,
                    model,
                    record["value"],
                    record["raw_floor"],
                    record["sales"],
                    record["confidence"],
                    record["discount"],
                    record["fetched_at"],
                    json.dumps(record.get("samples", [])),
                ),
            )
            conn.commit()
        _MEM_CACHE.pop(abs_path, None)


def _model_tokens(part, model):
    """Extract required identifying tokens from a normalized part model."""
    clean = re.sub(r"[()]", " ", model.upper())
    stop = {"CORE", "RYZEN", "DESKTOP", "SERVER", "LAPTOP", "WIFI", "WI-FI", "GAMING", "PRO", "PLUS"}
    tokens = []
    for tok in clean.split():
        if part == "mobo" and tok in ("ASUS", "MSI", "GIGABYTE", "ASROCK", "EVGA", "BIOSTAR", "NZXT"):
            continue
        if tok in stop:
            continue
        if len(tok) >= 2:
            tokens.append(tok)
    return tokens


def title_matches_model(part, model, title):
    """Strict check that an eBay listing title is for this exact single part."""
    if not title or JUNK_RE.search(title):
        return False
    if part != "ram" and COMBO_RE.search(title):
        return False
    if part == "mobo" and re.search(r"\b(?:i[3579]-\d{4,5}|ryzen\s+[3579]\s+\d{4})\b", title, re.I):
        return False
    if part == "cpu" and re.search(r"\b(?:motherboard|mobo|mainboard)\b", title, re.I):
        return False
    if part == "ram":
        # Reject ECC/registered/RDIMM/server/SODIMM memory when pricing consumer desktop RAM.
        wants_server = bool(re.search(r"\b(?:ecc|server|rdimm|lrdimm|reg)\b", model, re.I))
        wants_laptop = bool(re.search(r"\b(?:so-?dimm|laptop)\b", model, re.I))
        if not wants_server and not wants_laptop and SERVER_RAM_RE.search(title):
            return False
        m_cap = re.search(r"\b(\d{1,3})\s*GB\b", model, re.I)
        if m_cap:
            want_gb = int(m_cap.group(1))
            m_kit = re.search(r"\b([1-8])\s*[x×]\s*(\d{1,2})\s*GB\b", title, re.I)
            if m_kit:
                if int(m_kit.group(1)) * int(m_kit.group(2)) != want_gb:
                    return False
            else:
                t_caps = [int(x) for x in re.findall(r"\b(\d{1,3})\s*GB\b", title, re.I)]
                if t_caps and want_gb not in t_caps:
                    return False

    t_upper = title.upper()
    m_upper = model.upper()
    tokens = _model_tokens(part, model)
    if not tokens:
        return False

    # Require every identifying token (with hyphen-flexible matching) to appear in title.
    t_compact = re.sub(r"[^A-Z0-9]", "", t_upper)
    for tok in tokens:
        if tok in t_upper:
            continue
        tok_compact = re.sub(r"[^A-Z0-9]", "", tok)
        if tok_compact and tok_compact in t_compact:
            continue
        return False

    # Guard against GPU/CPU variant mismatches (e.g. searching "RTX 3060" matching "RTX 3060 Ti"
    # or "RTX 3060Ti", or searching "i5-9400" matching "i5-9400F").
    if part == "gpu":
        for suf in ("TI", "SUPER", "XT", "XTX", "GRE"):
            in_model = bool(re.search(rf"(?:\b|\d){suf}\b", m_upper))
            in_title = bool(re.search(rf"(?:\b|\d){suf}\b", t_upper))
            if in_model != in_title:
                return False
        m_vram = re.search(r"\b(\d{1,2})GB\b", m_upper)
        if m_vram:
            t_vrams = re.findall(r"\b(\d{1,2})GB\b", t_upper)
            if t_vrams and m_vram.group(1) not in t_vrams:
                return False

    if part == "cpu":
        # Check exact CPU model number token so "i5-9400" doesn't match "i5-9400F" or "i5-9400T".
        m_num = re.search(r"\b(\d{4,5}[A-Z0-9]{0,3})\b", m_upper)
        if m_num:
            exact = m_num.group(1)
            if not re.search(rf"(?<![A-Z0-9]){re.escape(exact)}(?![A-Z0-9])", t_upper):
                return False

    return True


def compute_strict_bin_value(totals, discount=None, top_n=None, min_comps=None):
    """
    Core strict valuation algorithm on a list of clean landed BIN prices.

    Returns dict {"value", "raw_floor", "sales", "confidence", "discount", "samples"}
    or None if there are fewer than min_comps clean listings.
    """
    disc = config.ACTIVE_BIN_DISCOUNT if discount is None else discount
    n_cap = config.ACTIVE_BIN_TOP_N if top_n is None else top_n
    req = config.ACTIVE_BIN_MIN_COMPS if min_comps is None else min_comps

    clean = sorted(float(x) for x in totals if x is not None and x > 0)
    if len(clean) < req:
        return None

    # Trim the single lowest listing when we have >= 5 comps so a broken/mislisted outlier
    # cannot artificially crush the floor.
    trimmed = clean[1:] if len(clean) >= 5 else clean
    bucket = trimmed[:n_cap]

    # Strict conservative floor: 33rd percentile of the lowest-N clean BIN listings.
    idx = max(0, (len(bucket) - 1) // 3)
    raw_floor = round(bucket[idx], 2)
    value = round(raw_floor * (1.0 - disc), 2)
    confidence = "high" if len(clean) >= 5 else "medium"
    return {
        "value": value,
        "raw_floor": raw_floor,
        "sales": len(clean),
        "confidence": confidence,
        "kind": "active_bin",
        "discount": disc,
        "fetched_at": time.time(),
        "samples": [round(x, 2) for x in bucket],
    }


def _can_call_live_ebay():
    if not config.ACTIVE_BIN_ENABLED:
        return False
    if not (os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET")):
        return False
    # Never trigger surprise live BIN queries against the local E2E fake server unless explicitly enabled.
    if "api.ebay.com" not in ebay_api.BROWSE_URL and not os.environ.get("ALLOW_TEST_ACTIVE_BIN"):
        return False
    return True


def fetch_active_bin(part, model, force_refresh=False, db_path=CACHE_DB):
    """
    Fetch (or read cached) strict active BIN valuation for a single part model.
    Returns valuation dict or None if unavailable or below minimum comp count.
    """
    if part not in PART_CATEGORIES or not model:
        return None
    if not force_refresh:
        cached = get_cached(part, model, db_path=db_path, include_miss=True)
        if cached is not None:
            return None if cached["value"] < 0 else cached
    if not _can_call_live_ebay():
        return None
    if hasattr(ebay_api, "budget_exhausted") and ebay_api.budget_exhausted():
        return None

    cat_id = PART_CATEGORIES[part]
    filters = [
        "buyingOptions:{FIXED_PRICE}",
        f"conditionIds:{{{USED_CONDITION_IDS}}}",
        f"itemLocationCountry:{config.ITEM_LOCATION_COUNTRY}",
    ]
    params = {
        "q": model,
        "category_ids": cat_id,
        "filter": ",".join(filters),
        "sort": "price",
        "limit": 50,
    }
    try:
        response = ebay_api.request_with_retry(
            "GET", ebay_api.BROWSE_URL, headers=ebay_api.api_headers(), params=params
        )
        if response.status_code != 200:
            return None
        items = response.json().get("itemSummaries", [])
    except Exception:
        return None

    totals = []
    for raw in items:
        try:
            parsed = ebay_api.parse_item(raw)
        except ValueError:
            continue
        if not title_matches_model(part, model, parsed["title"]):
            continue
        ship = parsed["shipping"]
        if ship is None:
            continue
        totals.append(parsed["price"] + ship)

    result = compute_strict_bin_value(totals)
    if result is None:
        save_cached(part, model, {
            "value": -1.0,
            "raw_floor": 0.0,
            "sales": len(totals),
            "confidence": "none",
            "discount": config.ACTIVE_BIN_DISCOUNT,
            "fetched_at": time.time(),
            "samples": [],
        }, db_path=db_path)
        return None
    result["priced_as"] = model
    save_cached(part, model, result, db_path=db_path)
    return result
