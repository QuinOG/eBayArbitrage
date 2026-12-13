"""
Dated sold comparisons ("comps") for the deal decision.

prices.csv holds undated medians. They still price the manual evaluator and specialist tools, but they
never qualify a deal. A deal needs a credible market snapshot built here from dated, used, single-unit
sales of the exact variant, entered or imported by the operator (for example from eBay Product Research).

Stored in data/sold_comps.csv, one row per sale:
    sale_id, sale_date, source, part, model, price, shipping, currency, region, condition,
    quantity, format, title, imported_at

Snapshot rules (config.COMPS_*): the median delivered sale (price + shipping, before buyer tax) of at
least 8 comparable sales in the last 30 days, at least one within 7 days, and a middle half no wider
than 25% of the median. Amounts are integer cents.

Usage:
    python market_comps.py import FILE.csv [--part gpu] [--source product_research]
    python market_comps.py import-sales-clean gpu      (data/gpu_sales_clean.csv from collect_sold.py)
    python market_comps.py show gpu "RTX 3060 12GB"
    python market_comps.py --comps-file C:/tmp/trial.csv import-sales-clean gpu   (trial run, live file untouched)
"""

import argparse
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import threading
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import config

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
COMPS_FILE = os.path.join(DATA_DIR, "sold_comps.csv")
FIELDS = ["sale_id", "sale_date", "source", "part", "model", "price", "shipping", "currency", "region",
          "condition", "quantity", "format", "title", "imported_at"]
PARTS = ("cpu", "mobo", "ram", "gpu")
USED = re.compile(r"^\s*(?:used|pre-?owned|3000)\s*$", re.IGNORECASE)
# Formats with a known transaction price. "best_offer" is an accepted offer whose paid price eBay hides.
KNOWN_PRICE_FORMATS = {"auction", "buy_it_now", "fixed_price", "accepted_offer"}
# Sales that do not describe one working unit of the variant.
NOT_COMPARABLE = re.compile(
    r"for\s+parts|not\s+working|non[- ]?working|broken|damaged|defective|faulty|as[- ]is|untested|"
    r"read\s+desc|\brepair|artifact|no\s+(?:post|display|video)|bent\s+pins?|missing|"
    r"\blot\b|\bbundle\b|\bcombo\b|\bkit\s+of\b|\bpcs\b|empty\s+box|box\s+only|\bonly\b.*\b(?:fan|cooler|shroud)\b",
    re.IGNORECASE)

_CACHE = {"path": None, "mtime": None, "index": {}}
_LOCK = threading.Lock()


# --- Money and dates ---

def to_cents(value):
    """Dollars (str, int, float or Decimal) to integer cents, or None when missing or invalid."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        amount = Decimal(str(value).replace("$", "").replace(",", "").strip())
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_date(value):
    """A sale date from YYYY-MM-DD, an ISO timestamp or 'Nov 20, 2026'. None when it can't be read."""
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%m/%d/%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.date()


def utc_now():
    return datetime.now(timezone.utc)


def iso_utc(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# --- Model identity ---

def exact_variant_problem(part, model):
    """None when model names one exact, comparable variant. Otherwise a short reason."""
    if not model:
        return "model not identified"
    if "unknown" in model.lower():
        return f"{model}: variant unknown"
    if part == "gpu":
        return None
    if part == "ram":
        if re.match(r"^DDR[123]\b", model):
            return f"{model}: memory generation too old"
        if not re.match(r"^DDR[45] Desktop \d+GB \(\d+x\d+GB\)", model):
            if "Desktop" not in model:
                return f"{model}: not desktop memory"
            return f"{model}: module count unknown"
        return None
    if part == "mobo":
        from data.sold_parser import MOBO_BRANDS
        brand = model.split()[0] if " " in model else ""
        if brand not in {name for name, _ in MOBO_BRANDS}:
            return f"{model}: board brand and model unknown (chipset only)"
        return None
    if part == "cpu":
        import scanner
        if scanner.MOBILE_CPU.search(model) or scanner.CPU_SERIES.search(model):
            return f"{model}: not one desktop CPU model"
        return None
    return f"{part} is not a supported component"


def model_from_title(part, title):
    """The scanner's name for the part in a sold title, or None when it is unclear."""
    import scanner
    if not title:
        return None
    model, problem = scanner.find_part(part, title)
    return None if problem else model


# --- Import ---

def _sale_key(row):
    if row.get("sale_id"):
        return f"{row.get('source') or ''}|{row['sale_id']}"
    raw = "|".join(str(row.get(k) or "") for k in ("part", "model", "sale_date", "title", "price", "shipping"))
    return "h:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def validate(row, *, today=None):
    """(clean row, None) for a comparable sale, or (None, reason) when it can't be used."""
    today = today or utc_now().date()
    part = str(row.get("part") or "").strip().lower()
    if part not in PARTS:
        return None, "unsupported part"
    sold = parse_date(row.get("sale_date"))
    if not sold:
        return None, "no sale date"
    if sold > today:
        return None, "sale date in the future"
    price = to_cents(row.get("price"))
    if price is None or price <= 0:
        return None, "no transaction price"
    shipping = to_cents(row.get("shipping"))
    if shipping is None or shipping < 0:
        return None, "shipping unknown"
    currency = str(row.get("currency") or "USD").strip().upper()
    if currency != "USD":
        return None, "not USD"
    region = str(row.get("region") or config.ITEM_LOCATION_COUNTRY).strip().upper()
    if region != config.ITEM_LOCATION_COUNTRY:
        return None, "other region"
    condition = str(row.get("condition") or "").strip()
    if not USED.match(condition):
        return None, "not used condition"
    try:
        quantity = int(str(row.get("quantity") or "1").strip())
    except ValueError:
        return None, "quantity unknown"
    if quantity != 1:
        return None, "more than one unit"
    fmt = str(row.get("format") or "").strip().lower()
    if fmt not in KNOWN_PRICE_FORMATS:
        return None, "transaction price unknown (accepted offer or unknown format)"
    title = str(row.get("title") or "").strip()
    if title and NOT_COMPARABLE.search(title):
        return None, "damaged, untested, bundle or lot"
    model = str(row.get("model") or "").strip()
    derived = model_from_title(part, title) if title else None
    if model and derived and derived != model:
        return None, f"title reads as {derived}, not {model}"
    model = model or derived
    problem = exact_variant_problem(part, model)
    if problem:
        return None, problem
    import scanner
    ok_spec, _ = scanner.meets_min_flip_spec({"title": title}, [{"part": part, "model": model}])
    if not ok_spec:
        return None, "below gaming minimum spec"
    clean = {
        "sale_id": str(row.get("sale_id") or "").strip(),
        "sale_date": sold.isoformat(),
        "source": str(row.get("source") or "operator").strip(),
        "part": part,
        "model": model,
        "price": f"{price / 100:.2f}",
        "shipping": f"{shipping / 100:.2f}",
        "currency": "USD",
        "region": region,
        "condition": "used",
        "quantity": "1",
        "format": fmt,
        "title": title[:200],
        "imported_at": str(row.get("imported_at") or iso_utc(utc_now())),
    }
    return clean, None


def read_comps(path=None):
    path = COMPS_FILE if path is None else path
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def write_comps(rows, path=None):
    path = COMPS_FILE if path is None else path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)
    with _LOCK:
        _CACHE["path"] = None


def import_rows(rows, *, path=None, part=None, source=None, today=None):
    """Validate, deduplicate and append sales. Returns {"added", "duplicates", "rejected": {reason: n}}."""
    path = COMPS_FILE if path is None else path
    existing = read_comps(path)
    seen = {_sale_key(r) for r in existing}
    report = {"added": 0, "duplicates": 0, "rejected": {}}
    added = []
    for row in rows:
        row = {**row}
        if part and not row.get("part"):
            row["part"] = part
        if source and not row.get("source"):
            row["source"] = source
        clean, reason = validate(row, today=today)
        if reason:
            report["rejected"][reason] = report["rejected"].get(reason, 0) + 1
            continue
        key = _sale_key(clean)
        if key in seen:
            report["duplicates"] += 1
            continue
        seen.add(key)
        added.append(clean)
    if added:
        write_comps(existing + added, path)
    report["added"] = len(added)
    return report


# Header spellings seen in operator exports, lower case, mapped to FIELDS.
HEADER_ALIASES = {
    "sale_id": ("sale_id", "item id", "item_id", "itemid", "item number", "order id", "transaction id"),
    "sale_date": ("sale_date", "sold_date", "date sold", "sold date", "date", "end date", "date of sale"),
    "price": ("price", "sold price", "sale price", "item price", "avg sold price", "transaction price"),
    "shipping": ("shipping", "shipping cost", "shipping price", "postage"),
    "currency": ("currency",),
    "region": ("region", "country", "item location"),
    "condition": ("condition", "item condition"),
    "quantity": ("quantity", "qty", "quantity sold"),
    "format": ("format", "listing format", "listing type", "buying format"),
    "title": ("title", "listing title", "item title"),
    "model": ("model", "variant"),
    "part": ("part", "component"),
    "source": ("source",),
}


def normalize_header(row):
    lowered = {str(k or "").strip().lower(): v for k, v in row.items()}
    out = {}
    for field, names in HEADER_ALIASES.items():
        for name in names:
            if lowered.get(name) not in (None, ""):
                out[field] = lowered[name]
                break
    fmt = str(out.get("format") or "").strip().lower().replace(" ", "_").replace("-", "_")
    out["format"] = {"fixed_price": "fixed_price", "buy_it_now": "buy_it_now", "bin": "buy_it_now",
                     "auction": "auction", "accepted_offer": "accepted_offer",
                     "best_offer_accepted_price_known": "accepted_offer"}.get(fmt, fmt)
    return out


def import_csv(src, *, path=None, part=None, source="operator", today=None):
    with open(src, newline="", encoding="utf-8-sig") as f:
        rows = [normalize_header(r) for r in csv.DictReader(f)]
    return import_rows(rows, path=path, part=part, source=source, today=today)


def import_sales_clean(part, src=None, *, path=None, today=None):
    """Import collect_sold.py output. Those pages are used-only sold searches with dated sales."""
    src = src or os.path.join(DATA_DIR, f"{part}_sales_clean.csv")
    rows = []
    with open(src, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("status") != "ok":
                continue
            rows.append({"sale_date": r.get("sold_date"), "price": r.get("price"), "shipping": r.get("shipping"),
                         "format": r.get("format"), "title": r.get("title"), "condition": "used",
                         "part": part, "source": "ebay_sold_paste"})
    return import_rows(rows, path=path, today=today)


# --- Snapshots ---

def _index(path=None):
    path = COMPS_FILE if path is None else path
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    with _LOCK:
        if _CACHE["path"] == path and _CACHE["mtime"] == mtime:
            return _CACHE["index"]
    index = {}
    for row in read_comps(path):
        sold = parse_date(row.get("sale_date"))
        price, shipping = to_cents(row.get("price")), to_cents(row.get("shipping"))
        if not sold or price is None or shipping is None:
            continue
        index.setdefault((row.get("part"), row.get("model")), []).append(
            {"sale_id": row.get("sale_id") or "", "sale_date": sold, "total_cents": price + shipping,
             "source": row.get("source") or ""})
    with _LOCK:
        _CACHE.update(path=path, mtime=mtime, index=index)
    return index


def comps_for(part, model, path=None):
    return list(_index(path).get((part, model), []))


def _median_floor(values):
    """Median in whole cents, rounded down so the market is never overstated."""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) // 2


def filter_qualified_rows(rows, *, min_for_trim=None, low_pct=None, high_pct=None):
    """
    Keep qualified sales from a list of comp dicts (each with integer total_cents).
    When there are at least min_for_trim (default 5) sales, drop outliers outside
    [-low_pct%, +high_pct%] of the exact median (default 0.5x to 2.0x median).
    """
    min_n = getattr(config, "QUALIFIED_SALES_MIN_COUNT", 5) if min_for_trim is None else min_for_trim
    lo_pct = getattr(config, "QUALIFIED_SALES_LOW_PCT", 50) if low_pct is None else low_pct
    hi_pct = getattr(config, "QUALIFIED_SALES_HIGH_PCT", 100) if high_pct is None else high_pct
    if len(rows) < min_n:
        return list(rows)
    ordered = sorted(r["total_cents"] for r in rows)
    n = len(ordered)
    mid = n // 2
    two_med = 2 * ordered[mid] if n % 2 else ordered[mid - 1] + ordered[mid]
    low_bound = (100 - lo_pct) * two_med
    high_bound = (100 + hi_pct) * two_med
    return [r for r in rows if low_bound <= 200 * r["total_cents"] <= high_bound]


def _center_floor(values):
    """
    Robust market center in whole cents (rounded down):
      - n >= 25: average of the middle 5 sorted sales (trims 80%+ of tails, smooths median steps)
      - 15 <= n < 25: average of the middle 3 sorted sales
      - n < 15: exact median (avoids skew on small samples)
    """
    ordered = sorted(values)
    n = len(ordered)
    if n >= 25:
        start = (n - 5) // 2
        band = ordered[start:start + 5]
        return sum(band) // len(band)
    if n >= 15:
        start = (n - 3) // 2
        band = ordered[start:start + 3]
        return sum(band) // len(band)
    return _median_floor(ordered)


def _midnight(day):
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def snapshot(part, model, *, now=None, comps=None, path=None):
    """
    The market for one exact variant. comps: optional list of {"sale_date", "total_cents", "sale_id"}.
    Returns a dict with credible (bool), reasons (codes) and the numbers behind them.
    """
    now = now or utc_now()
    today = now.astimezone(timezone.utc).date()
    rows = comps if comps is not None else comps_for(part, model, path)
    window_start = today - timedelta(days=config.COMPS_WINDOW_DAYS)
    recent_start = today - timedelta(days=config.COMPS_RECENT_DAYS)
    window = [r for r in rows if window_start <= r["sale_date"] <= today]
    window.sort(key=lambda r: r["sale_date"], reverse=True)
    qualified = filter_qualified_rows(window)
    totals = [r["total_cents"] for r in qualified]
    recent = [r["total_cents"] for r in qualified if r["sale_date"] >= recent_start]
    result = {
        "part": part, "model": model, "credible": False, "source": "sold_comps", "reasons": [],
        "market_cents": None, "sample_count": len(qualified), "qualified_sales": len(qualified),
        "raw_window_count": len(window), "outliers_removed": len(window) - len(qualified),
        "total_on_file": len(rows),
        "window_days": config.COMPS_WINDOW_DAYS, "low_cents": None, "high_cents": None,
        "q1_cents": None, "q3_cents": None, "newest_sale_date": None, "oldest_sale_date": None,
        "age_days": None, "recent_count": len(recent), "recent_median_cents": None,
        "snapshot_id": None, "valid_until": None,
    }
    if not rows:
        result["reasons"].append("no_market_data")
        return result
    if not window:
        result["reasons"].append("comps_stale")
        return result
    if not qualified:
        result["reasons"].append("comps_insufficient")
        return result
    ids = sorted(f"{r['sale_id'] or r['sale_date'].isoformat()}:{r['total_cents']}" for r in qualified)
    result.update(
        market_cents=_center_floor(totals), low_cents=min(totals), high_cents=max(totals),
        newest_sale_date=qualified[0]["sale_date"].isoformat(), oldest_sale_date=qualified[-1]["sale_date"].isoformat(),
        age_days=(today - qualified[0]["sale_date"]).days,
        snapshot_id=hashlib.sha1(f"{part}|{model}|{'|'.join(ids)}".encode()).hexdigest()[:16],
    )
    if len(totals) >= 2:
        q1, _, q3 = statistics.quantiles(totals, n=4, method="inclusive")
        result.update(q1_cents=int(q1), q3_cents=int(-(-q3 // 1)))
    if recent:
        result["recent_median_cents"] = _median_floor(recent)
    if len(qualified) < config.COMPS_MIN_SAMPLES:
        result["reasons"].append("comps_insufficient")
    if not recent:
        result["reasons"].append("comps_stale")
    if result["market_cents"] is not None and result["market_cents"] <= 0:
        result["reasons"].append("no_market_data")
    elif len(totals) >= 2:
        q1, _, q3 = statistics.quantiles(totals, n=4, method="inclusive")
        # 100 * (q3 - q1) > pct * median, kept exact by scaling instead of dividing.
        if Decimal(str(q3)) * 100 - Decimal(str(q1)) * 100 > Decimal(config.COMPS_MAX_IQR_PCT) * result["market_cents"]:
            result["reasons"].append("comps_too_dispersed")
    # The snapshot stays valid until the newest sale is no longer recent, or the Nth newest leaves the window.
    expiries = [_midnight(qualified[0]["sale_date"] + timedelta(days=config.COMPS_RECENT_DAYS + 1))]
    if len(qualified) >= config.COMPS_MIN_SAMPLES:
        nth = qualified[config.COMPS_MIN_SAMPLES - 1]["sale_date"]
        expiries.append(_midnight(nth + timedelta(days=config.COMPS_WINDOW_DAYS + 1)))
    result["valid_until"] = iso_utc(min(expiries))
    result["credible"] = not result["reasons"]
    return result


def coverage(path=None, now=None):
    """Every model with comps on file and whether its snapshot is credible, for diagnostics."""
    return [snapshot(part, model, now=now, path=path) for (part, model) in sorted(_index(path), key=str)]


def active_bin_snapshot(part, model, *, now=None, sold_fallback=None):
    """
    Live Buy-It-Now market snapshot from active_bin.py (eBay Browse API).
    Used when dated sold comps in data/sold_comps.csv are missing or stale.
    """
    if not config.ACTIVE_BIN_ENABLED:
        return None
    if (part, model) in config.PRICE_REVIEWS or exact_variant_problem(part, model):
        return None
    import active_bin
    rec = active_bin.get_cached(part, model)
    if not rec:
        return None
    sales = int(rec.get("sales") or 0)
    if sales < config.ACTIVE_BIN_MIN_COMPS or rec.get("confidence") not in ("high", "medium"):
        return None
    market_cents = to_cents(rec.get("value"))
    if market_cents is None or market_cents <= 0:
        return None
    # Never price above recent 30-day sold comps when at least 3 dated sales exist.
    if (sold_fallback and (sold_fallback.get("sample_count") or 0) >= 3
            and sold_fallback.get("market_cents") and sold_fallback["market_cents"] > 0):
        market_cents = min(market_cents, int(sold_fallback["market_cents"]))
    now = now or utc_now()
    fetched_at = rec.get("fetched_at")
    if fetched_at:
        fetched_dt = datetime.fromtimestamp(float(fetched_at), tz=timezone.utc)
        valid_dt = fetched_dt + timedelta(days=config.ACTIVE_BIN_TTL_DAYS)
        if valid_dt <= now:
            return None
        newest_date = fetched_dt.date().isoformat()
        age_days = max(0, (now.astimezone(timezone.utc).date() - fetched_dt.date()).days)
    else:
        valid_dt = now + timedelta(days=config.ACTIVE_BIN_TTL_DAYS)
        newest_date = now.astimezone(timezone.utc).date().isoformat()
        age_days = 0
    return {
        "part": part,
        "model": model,
        "credible": True,
        "source": "active_bin",
        "reasons": [],
        "market_cents": market_cents,
        "sample_count": sales,
        "qualified_sales": 0,
        "total_on_file": sales,
        "window_days": config.ACTIVE_BIN_TTL_DAYS,
        "low_cents": to_cents(rec.get("raw_floor")) or market_cents,
        "high_cents": to_cents(rec.get("raw_floor")) or market_cents,
        "q1_cents": None,
        "q3_cents": None,
        "newest_sale_date": newest_date,
        "oldest_sale_date": newest_date,
        "age_days": age_days,
        "recent_count": sales,
        "recent_median_cents": None,
        "snapshot_id": hashlib.sha1(f"active_bin|{part}|{model}|{market_cents}|{sales}".encode()).hexdigest()[:16],
        "valid_until": iso_utc(valid_dt),
    }


def prices_csv_snapshot(part, model, *, now=None):
    """
    MVP fallback using data/prices.csv sold medians (via prices.lookup) when dated 7-day sold_comps.csv
    and active_bin.py do not have a credible snapshot for this exact variant.
    """
    if not getattr(config, "ALLOW_PRICES_CSV_FALLBACK", False):
        return None
    if (part, model) in config.PRICE_REVIEWS or exact_variant_problem(part, model):
        return None
    import prices
    row = prices.lookup(part, model)
    if not row or row.get("kind") == "fallback":
        return None
    market_cents = to_cents(row.get("value"))
    if market_cents is None or market_cents <= 0:
        return None
    sales = max(0, int(row.get("sales") or 0))
    source = row.get("kind") or "prices_csv"
    qualified_sales = 0 if source == "active_bin" else sales
    now = now or utc_now()
    valid_dt = now + timedelta(days=1)
    return {
        "part": part,
        "model": model,
        "credible": True,
        "source": source,
        "reasons": [],
        "market_cents": market_cents,
        "sample_count": sales,
        "qualified_sales": qualified_sales,
        "total_on_file": sales,
        "window_days": 90,
        "low_cents": market_cents,
        "high_cents": market_cents,
        "q1_cents": None,
        "q3_cents": None,
        "newest_sale_date": None,
        "oldest_sale_date": None,
        "age_days": None,
        "recent_count": 0,
        "recent_median_cents": None,
        "snapshot_id": hashlib.sha1(f"prices_csv|{part}|{model}|{market_cents}|{sales}".encode()).hexdigest()[:16],
        "valid_until": iso_utc(valid_dt),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import dated sold comparisons and inspect market snapshots.")
    parser.add_argument("--comps-file", default=COMPS_FILE,
                        help="comps CSV to read and write (default data/sold_comps.csv). Use a temp path for a trial import.")
    parser.add_argument("--today", help="YYYY-MM-DD to judge sale dates and the 30-day window against (default: today)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("import", help="import an operator CSV")
    imp.add_argument("file")
    imp.add_argument("--part", choices=PARTS)
    imp.add_argument("--source", default="operator")
    sc = sub.add_parser("import-sales-clean", help="import data/<part>_sales_clean.csv")
    sc.add_argument("part", choices=PARTS)
    sc.add_argument("--src", help="sales_clean CSV to read (default data/<part>_sales_clean.csv)")
    show = sub.add_parser("show", help="print a model's market snapshot")
    show.add_argument("part", choices=PARTS)
    show.add_argument("model")
    sub.add_parser("coverage", help="print every model's snapshot status")
    args = parser.parse_args(argv)
    path = args.comps_file
    today = parse_date(args.today) if args.today else None
    if args.today and not today:
        parser.error(f"--today {args.today!r} is not a date")
    now = _midnight(today) + timedelta(hours=12) if today else None
    if args.cmd == "import":
        print(json.dumps(import_csv(args.file, path=path, part=args.part, source=args.source, today=today), indent=2))
    elif args.cmd == "import-sales-clean":
        print(json.dumps(import_sales_clean(args.part, args.src, path=path, today=today), indent=2))
    elif args.cmd == "show":
        print(json.dumps(snapshot(args.part, args.model, now=now, path=path), indent=2))
    else:
        for snap in coverage(path=path, now=now):
            state = "ok" if snap["credible"] else ",".join(snap["reasons"])
            print(f"{snap['part']:<5} {snap['model']:<40} {snap['sample_count']:>3} sales  {state}")


if __name__ == "__main__":
    sys.exit(main())
