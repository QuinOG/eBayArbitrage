"""
The one deal decision every surface uses (feed, counts, alerts, inventory suggestions).

A listing is a deal only when all of these hold:
  1. A live, fixed-price listing of one used desktop component (GPU, CPU, motherboard, desktop RAM kit).
     Whole PCs, combos, lots, auctions and multi-variation listings stay in the specialist tools.
  2. The exact variant is known (VRAM size, Ti/Super, DDR generation and module count, board model).
  3. The condition field says used, and the seller affirmatively says it works, with no fault,
     untested or missing-part wording anywhere in the title, condition notes, specifics or description.
  4. Delivered cost is known: price + shipping + estimated tax (rounded up). Unknown shipping rejects.
  5. A credible, dated used sold snapshot (market_comps.py) and, in integer cents,
         100 * delivered_cents <= (100 - min_discount_pct) * market_cents
     A profit estimate never overrides this.

decide() returns the decision. apply() stores it on the listing as deal_decision and sets is_deal.
"""

import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from fractions import Fraction

import config
import market_comps

DECISION_VERSION = "deal-gate-1"

MESSAGES = {
    "specialist_listing_type": "Whole PCs, combos and bundles are evaluated in the specialist tools.",
    "not_fixed_price": "Auctions can't establish a purchase price.",
    "fixed_price_unconfirmed": "eBay did not confirm a Buy It Now price.",
    "variation_listing": "Multi-variation listing: the price may belong to another variation.",
    "not_available": "eBay reports the listing is no longer available.",
    "accessory": "Looks like an accessory or empty box.",
    "bundle": "Bundle of several parts.",
    "laptop_or_oem": "Laptop, mini PC or OEM part.",
    "no_part_identified": "No component identified.",
    "multiple_parts": "More than one component in the listing.",
    "missing_part": "A part is missing or excluded.",
    "lot_or_quantity": "More than one unit.",
    "ambiguous_model": "The listing names several models.",
    "component_not_supported": "Component type is not evaluated for deals yet.",
    "variant_unknown": "The exact variant is unknown.",
    "below_min_spec": "Below the minimum spec for gaming builds.",
    "unsupported_variant": "A variant gaming desktops can't use (engineering sample, mining, laptop, Mac or server part).",
    "condition_not_used": "Condition is not Used.",
    "condition_unknown": "Condition not stated.",
    "condition_not_working": "Listed as for parts or not working.",
    "details_missing": "Seller description and specifics were not checked.",
    "fault_reported": "The listing mentions a fault, damage or a missing part.",
    "untested": "The seller has not tested it or sells it as-is.",
    "working_evidence_missing": "The seller does not say it works.",
    "price_unknown": "Purchase price unknown.",
    "shipping_unknown": "Shipping cost unknown.",
    "no_market_data": "No dated sold comparisons for this variant.",
    "comps_insufficient": "Too few recent comparable sales.",
    "comps_stale": "No comparable sale in the last week.",
    "comps_too_dispersed": "Comparable sales vary too much to trust the median.",
    "discount_below_minimum": "Delivered cost is not far enough below the market.",
    "recent_prices_erase_discount": "Recent sales have dropped enough to erase the discount.",
}
MARKET_REASONS = {"no_market_data", "comps_insufficient", "comps_stale", "comps_too_dispersed"}


# --- Condition evidence ---

SENTENCE = re.compile(r"(?<=[.!?])\s+|[\n;•|]+|\s+-\s+")
CONTRAST = re.compile(r"\b(?:but|however|although|though|except|yet)\b", re.IGNORECASE)
NEGATOR = re.compile(r"\b(?:no|not|never|without|zero|none|nor|free\s+of|free\s+from)\b|n't\b|n’t\b", re.IGNORECASE)

# Phrases that are faults even though they contain "no" or "not".
HARD_FAULT = re.compile(
    r"\bno\s+(?:post|display|video(?:\s+output)?|signal|picture|image|power|boot)\b(?!\s*(?:issues?|problems?))|"
    r"\bnot\s+(?:working|functional|functioning|recognized|detected|posting|booting|spinning)\b|"
    r"\bnon[- ]?(?:working|functional)\b|"
    r"\b(?:won'?t|doesn'?t|does\s+not|will\s+not|can'?t|cannot|fails?\s+to)\s+(?:post|boot|work|power|turn\s+on|display|detect)\b|"
    r"\bfor\s+parts\b|\bparts\s+only\b|\bparts\s*(?:/|or)\s*repair\b",
    re.IGNORECASE)
FAULT = re.compile(
    r"\bartifact(?:s|ing|ed)?\b|\bcrash(?:es|ing|ed)?\b|\bblack\s+screens?\b|\bblue\s+screens?\b|\bbsod\b|"
    r"\bdead\b|\bdefective\b|\bfaulty\b|\bbroken\b|\bdamaged?\b|\bcracked\b|\bbent\b|\bburn(?:t|ed|\s+marks?)\b|"
    r"\bscorch\w*|\boverheat\w*|\bthermal\s+throttl\w*|\bintermittent\w*|\bunstable\b|\binstability\b|"
    r"\bfreez(?:e|es|ing)\b|\bstutter\w*|\bglitch\w*|\bcode\s*43\b|\bcorrosion\b|\bcorroded\b|"
    r"\b(?:liquid|water)\s+damage\b|\brepair(?:ed|s)?\b|\breflow(?:ed)?\b|\breball(?:ed)?\b|"
    r"\bneeds?\s+(?:work|repair|fix\w*|bios|attention)\b|\bfans?\s+(?:noise|noisy|rattl\w*|grind\w*|click\w*|"
    r"not\s+spinning|broken)\b|\bissues?\b|\bproblems?\b|\berrors?\b|"
    r"\bmissing\b(?!\s+(?:the\s+)?(?:original\s+|retail\s+)?(?:box|packaging|manual|accessor\w*|paperwork))",
    re.IGNORECASE)
# Generic words that sellers use in return boilerplate: "If you have any issues, contact me."
BOILERPLATE_TERMS = re.compile(r"^(?:issues?|problems?|errors?|damaged?|broken|defective|dead|missing)$", re.IGNORECASE)
BOILERPLATE_BEFORE = re.compile(r"\b(?:if|should|in\s+case|contact|message|return\w*|refund|guarantee\w*|doa|"
                                r"arrives?|shipping|transit|insured)\b", re.IGNORECASE)
UNTESTED = re.compile(
    r"\buntested\b|\bnot\s+(?:been\s+)?tested\b|\b(?:unable|no\s+way)\s+to\s+test\b|\b(?:can'?t|cannot|couldn'?t)\s+test\b|"
    r"\b(?:haven'?t|have\s+not|has\s+not|hasn'?t|did\s+not|didn'?t)\s+(?:been\s+)?test(?:ed)?\b|\bas[- ]is\b|"
    r"\bsold\s+as\s+(?:is|seen)\b|\bno\s+returns?\s+(?:accepted\s+)?(?:as[- ]is)\b",
    re.IGNORECASE)
WORKING = re.compile(
    r"\btested\s*(?:and|&|,|/)?\s*(?:fully\s+)?(?:works?|working|functional)\b|\bfully\s+(?:tested|functional|working|operational)\b|"
    r"\bworks?\s+(?:great|perfectly|perfect|fine|flawlessly|well|as\s+(?:it\s+)?should|100\s*%|like\s+new)\b|"
    r"\bworking\s+(?:perfectly|great|fine|condition|order|pull)\b|\bin\s+(?:full\s+|perfect\s+|good\s+)?working\s+"
    r"(?:order|condition)\b|\b100\s*%\s*(?:working|functional|tested)\b|\bstress[- ]tested\b|"
    r"\bpulled\s+from\s+(?:a\s+|my\s+)?working\s+(?:pc|system|build|computer|rig)\b|\bworking\s+(?:pc|system)\s+pull\b",
    re.IGNORECASE)
# Words that can sit between a negator and a fault it still governs: "no artifacts, crashes or issues".
LIST_FILLER = re.compile(
    r"^(?:[\s,/&]|\b(?:any|signs?|of|known|physical|major|minor|visual|graphical|display|screen|or|and|nor|the|a|"
    r"evidence|history|had|has|have|ever|with|shows?|showed|showing|experienced|issues?|problems?|"
    r"artifacts?|artifacting|crash(?:es|ing)?|errors?|damage|cracks?|bent|broken|pins?|overheating|"
    r"throttling|stuttering|glitch(?:es|ing)?|freezes|freezing|bsods?|whatsoever|at\s+all)\b)*$",
    re.IGNORECASE)
NEGATED_AFTER = re.compile(r"^\s*(?:[:=-]\s*)?(?:none|no|n/?a|free)\b|^-free\b", re.IGNORECASE)


def _sentences(text):
    return [s.strip() for s in SENTENCE.split(text or "") if s and s.strip()]


def _excerpt(sentence, match, width=140):
    start = max(0, match.start() - 50)
    return sentence[start:start + width].strip()


def _negated(sentence, match):
    """True when a negator governs this match inside its clause."""
    before = CONTRAST.split(sentence[:match.start()])[-1]
    if NEGATED_AFTER.search(sentence[match.end():match.end() + 12]):
        return True
    for neg in reversed(list(NEGATOR.finditer(before))):
        if LIST_FILLER.match(before[neg.end():]):
            return True
    return False


def _sources(listing):
    import scanner
    out = [("title", [listing.get("title") or ""])]
    cond = listing.get("condition_description")
    if cond:
        out.append(("condition notes", [cond] if isinstance(cond, str) else list(cond)))
    out.append(("item specifics", list(listing.get("specifics") or [])))
    out.append(("description", scanner.description_lines(listing)))
    return out


def condition_evidence(listing):
    """Seller statements about working condition, with the matching excerpts."""
    working, faults, untested = [], [], []
    for source, lines in _sources(listing):
        for line in lines:
            for sentence in _sentences(line):
                for m in HARD_FAULT.finditer(sentence):
                    faults.append({"source": source, "text": _excerpt(sentence, m)})
                hard_spans = [m.span() for m in HARD_FAULT.finditer(sentence)]
                for m in UNTESTED.finditer(sentence):
                    if not any(s <= m.start() < e for s, e in hard_spans):
                        untested.append({"source": source, "text": _excerpt(sentence, m)})
                untested_spans = [m.span() for m in UNTESTED.finditer(sentence)]
                for m in FAULT.finditer(sentence):
                    if any(s <= m.start() < e for s, e in hard_spans):
                        continue
                    if _negated(sentence, m):
                        continue
                    if BOILERPLATE_TERMS.match(m[0]) and BOILERPLATE_BEFORE.search(sentence[:m.start()]):
                        continue
                    faults.append({"source": source, "text": _excerpt(sentence, m)})
                for m in WORKING.finditer(sentence):
                    if any(s <= m.start() < e or m.start() <= s < m.end() for s, e in untested_spans):
                        continue
                    if re.search(r"\b(?:not|never|n't)\s+(?:\w+\s+)?$", sentence[:m.start()], re.IGNORECASE):
                        continue
                    working.append({"source": source, "text": _excerpt(sentence, m)})
    has_details = bool(listing.get("specifics") or listing.get("description") or listing.get("condition_description"))
    if faults:
        status = "fault_reported"
    elif untested:
        status = "untested"
    elif not has_details:
        status = "details_missing"
    elif not working:
        status = "no_working_claim"
    else:
        status = "seller_claims_working"
    return {
        "status": status,
        "condition": listing.get("condition") or "",
        "condition_id": listing.get("condition_id") or "",
        "details_checked": has_details,
        "working": working[:3],
        "faults": (faults + untested)[:5],
        "note": "Seller claim, not an independent test. Bench test on receipt.",
    }


def condition_field_reason(listing):
    cid = str(listing.get("condition_id") or "").strip()
    text = str(listing.get("condition") or "").strip().lower()
    if cid == "7000" or "not working" in text or "for parts" in text:
        return "condition_not_working"
    if cid:
        return None if cid in config.DEAL_CONDITION_IDS else "condition_not_used"
    if not text or text == "not specified":
        return "condition_unknown"
    if text in ("used", "pre-owned", "preowned"):
        return None
    return "condition_not_used"


# --- Cost ---

def delivered_cost(listing):
    """Cost breakdown in integer cents. Tax is an estimate rounded up. None values when unknown."""
    price = market_comps.to_cents(listing.get("price"))
    shipping_unknown = listing.get("shipping") is None or bool(listing.get("shipping_unknown"))
    shipping = None if shipping_unknown else market_comps.to_cents(listing.get("shipping"))
    cost = {"price_cents": price, "shipping_cents": shipping, "tax_cents": None, "delivered_cents": None,
            "tax_rate": config.SALES_TAX_RATE, "tax_on_shipping": config.TAX_ON_SHIPPING,
            "assumptions": [f"Sales tax estimated at {config.SALES_TAX_RATE * 100:g}%, rounded up."]}
    if price is None or price < 0 or shipping is None or shipping < 0:
        return cost
    taxable = price + shipping if config.TAX_ON_SHIPPING else price
    tax = int((Decimal(taxable) * Decimal(str(config.SALES_TAX_RATE))).to_integral_value(rounding=ROUND_CEILING))
    cost.update(tax_cents=tax, delivered_cents=price + shipping + tax)
    return cost


def meets_discount(delivered_cents, market_cents, min_discount_pct):
    """100 * delivered <= (100 - pct) * market, exact, with a positive market."""
    if delivered_cents is None or not market_cents or market_cents <= 0:
        return False
    pct = Fraction(str(min_discount_pct))
    return 100 * delivered_cents <= (100 - pct) * market_cents


def max_delivered_cents(market_cents, min_discount_pct):
    if not market_cents or market_cents <= 0:
        return None
    return int((100 - Fraction(str(min_discount_pct))) * market_cents // 100)


# --- Decision ---

def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_iso(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _type_reasons(listing, search):
    import scanner
    reasons = []
    search = search or {}
    name = str(search.get("name") or "")
    multi_part_search = len(search.get("parts") or []) > 1 and name != scanner.MANUAL_SEARCH["name"]
    if search.get("combo") or "combo" in name.lower() or multi_part_search:
        reasons.append("specialist_listing_type")
    options = [str(o).upper() for o in (listing.get("buying_options") or [])]
    if (str(listing.get("buying_option") or "").upper() == "AUCTION" or "AUCTION" in options
            or listing.get("bid_count") is not None or listing.get("end_date") and not options):
        reasons.append("not_fixed_price")
    elif "FIXED_PRICE" not in options:
        reasons.append("fixed_price_unconfirmed")
    if listing.get("item_group"):
        reasons.append("variation_listing")
    if str(listing.get("availability") or "").upper() in ("OUT_OF_STOCK", "UNAVAILABLE"):
        reasons.append("not_available")
    flags = " ".join(listing.get("flags") or [])
    title = listing.get("title") or ""
    if "accessory or an empty box" in flags:
        reasons.append("accessory")
    if "Bundle in the" in flags or scanner.BUNDLE.search(title):
        reasons.append("bundle")
    specifics_text = " ".join(str(s) for s in (listing.get("specifics") or []))
    desc_lines = scanner.description_lines(listing)
    desc_text = " ".join(desc_lines)
    if (scanner.PREBUILT.search(title) or scanner.SMALL_PC.search(title)
            or scanner.LAPTOP_RAM.search(title) or scanner.LAPTOP_RAM.search(specifics_text)
            or scanner.SODIMM_PART_NUMBERS.search(desc_text)
            or scanner._match_non_negated_desc(scanner.SODIMM_STRICT, desc_lines)):
        reasons.append("laptop_or_oem")
    return reasons


def _identity_reasons(listing):
    parts = listing.get("parts") or []
    reasons = []
    flags = " ".join(listing.get("flags") or [])
    if not parts:
        reasons.append("no_part_identified")
    elif len(parts) > 1:
        reasons.append("multiple_parts")
    if listing.get("missing"):
        reasons.append("missing_part")
    if any(int(p.get("quantity") or 1) != 1 for p in parts) or "Lot of" in flags or "pieces but names" in flags:
        reasons.append("lot_or_quantity")
    if "several" in flags:
        reasons.append("ambiguous_model")
    if len(parts) == 1:
        part = parts[0]
        if part["part"] not in config.DEAL_COMPONENTS:
            reasons.append("component_not_supported")
        elif market_comps.exact_variant_problem(part["part"], part.get("model")):
            reasons.append("variant_unknown")
        if listing.get("meets_min_spec") is False:
            note = str(listing.get("min_spec_note") or "")
            reasons.append("unsupported_variant" if note.startswith("Unsupported variant") else "below_min_spec")
        if part["part"] == "ram":
            import scanner
            header = " ".join([listing.get("title") or "", *(str(s) for s in (listing.get("specifics") or []))])
            if not (scanner.DESKTOP_GAMING_RAM.search(header) or scanner.DESKTOP_FORM_CONFIRM.search(header)):
                reasons.append("unsupported_variant")
    return reasons


def default_snapshot(part, model, *, now=None):
    """Dated sold comps first, then live cached active BIN floor, then MVP prices.csv median."""
    sold = market_comps.snapshot(part, model, now=now)
    if sold["credible"]:
        return sold
    ab = market_comps.active_bin_snapshot(part, model, now=now, sold_fallback=sold)
    if ab and ab["credible"]:
        return ab
    csv_snap = market_comps.prices_csv_snapshot(part, model, now=now)
    if csv_snap and csv_snap["credible"]:
        return csv_snap
    return sold


def decide(listing, search=None, *, now=None, snapshot_fn=None, min_discount_pct=None):
    """The deal decision for one scored listing (scanner.score_listing output)."""
    now = now or datetime.now(timezone.utc)
    pct = config.DEAL_MIN_DISCOUNT_PCT if min_discount_pct is None else min_discount_pct
    snapshot_fn = snapshot_fn or (lambda part, model: default_snapshot(part, model, now=now))
    reasons = _type_reasons(listing, search) + _identity_reasons(listing)

    cond_reason = condition_field_reason(listing)
    if cond_reason:
        reasons.append(cond_reason)
    evidence = condition_evidence(listing)
    reasons.append({"fault_reported": "fault_reported", "untested": "untested", "details_missing": "details_missing",
                    "no_working_claim": "working_evidence_missing"}.get(evidence["status"]))

    cost = delivered_cost(listing)
    if cost["price_cents"] is None or cost["price_cents"] <= 0:
        reasons.append("price_unknown")
    if cost["shipping_cents"] is None:
        reasons.append("shipping_unknown")

    parts = listing.get("parts") or []
    part = parts[0] if len(parts) == 1 else None
    market = None
    if part and not market_comps.exact_variant_problem(part["part"], part.get("model")):
        market = snapshot_fn(part["part"], part["model"])
        reasons.extend(market["reasons"])
    market_cents = market["market_cents"] if market else None
    delivered = cost["delivered_cents"]
    if market and market["credible"] and delivered is not None:
        if not meets_discount(delivered, market_cents, pct):
            reasons.append("discount_below_minimum")
        recent = market.get("recent_median_cents")
        if (recent and market.get("recent_count", 0) >= config.COMPS_RECENT_MIN_SAMPLES
                and recent < market_cents and not meets_discount(delivered, recent, pct)):
            reasons.append("recent_prices_erase_discount")

    reasons = list(dict.fromkeys(r for r in reasons if r))
    expiries = [now + timedelta(minutes=config.DEAL_DECISION_TTL_MINUTES)]
    for value in ((market or {}).get("valid_until"), listing.get("end_date"), listing.get("item_end_date")):
        moment = _parse_iso(value)
        if moment:
            expiries.append(moment)
    discount_pct = None
    if market_cents and market_cents > 0 and delivered is not None:
        discount_pct = round((market_cents - delivered) * 100 / market_cents, 2)
    if market is None:
        qualified_sales = 0
    elif "qualified_sales" in market:
        qualified_sales = int(market.get("qualified_sales") or 0)
    elif market.get("source") == "active_bin":
        qualified_sales = 0
    else:
        qualified_sales = int(market.get("sample_count") or 0)
    min_qualified = getattr(config, "QUALIFIED_SALES_MIN_COUNT", 5)
    return {
        "version": DECISION_VERSION,
        "eligible": not reasons,
        "reasons": reasons,
        "reason_details": [{"code": r, "message": MESSAGES.get(r, r)} for r in reasons],
        "decided_at": _iso(now),
        "expires_at": _iso(min(expiries)),
        "listing_id": listing.get("item_id") or "",
        "part": part["part"] if part else None,
        "variant": part["model"] if part else None,
        "market_cents": market_cents,
        "delivered_cents": delivered,
        "discount_pct": discount_pct,
        "min_discount_pct": pct,
        "max_delivered_cents": max_delivered_cents(market_cents, pct),
        "sample_count": market["sample_count"] if market else 0,
        "qualified_sales": qualified_sales,
        "qualified_sales_verified": qualified_sales >= min_qualified,
        "condition_evidence": evidence,
        "cost": cost,
        "market": market,
    }


def apply(listing, search=None, **kwargs):
    """Store the decision on the listing. is_deal follows the decision only."""
    decision = decide(listing, search, **kwargs)
    listing["deal_decision"] = decision
    listing["is_deal"] = decision["eligible"]
    return listing


def needs_details(decision):
    """True when only the unread description stands between this listing and a deal."""
    return set(decision["reasons"]) == {"details_missing"}


def summarize(listings):
    """Counts for diagnostics: eligible, rejected, rejections by reason, and listings blocked by price data."""
    by_reason, eligible, no_price = {}, 0, 0
    for listing in listings:
        decision = listing.get("deal_decision") or {}
        if decision.get("eligible"):
            eligible += 1
            continue
        reasons = decision.get("reasons") or []
        for r in reasons:
            by_reason[r] = by_reason.get(r, 0) + 1
        if MARKET_REASONS & set(reasons):
            no_price += 1
    return {"version": DECISION_VERSION, "eligible": eligible, "rejected": len(listings) - eligible,
            "by_reason": dict(sorted(by_reason.items(), key=lambda kv: -kv[1])), "no_price_data": no_price}
