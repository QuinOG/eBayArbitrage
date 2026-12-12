"""
Shopping plan: one coherent 4-slot build (GPU, CPU, motherboard, desktop RAM)
from eligible eBay listings plus free owned stock, for the scanner hero.

recommend_build(listings, inventory, *, now=None, ...) is read-only. It never
writes inventory, never reserves stock and never calls eBay. It returns a
JSON-safe dict (see docs/shopping-plan.md for the contract).

Rules
  * A listing is usable only when inventory.listing_recommendable() passes
    (deal_decision.eligible is True and expires_at is a future ISO UTC time).
    Duplicate listing ids are counted once.
  * Owned stock comes from inventory.usable_stock(): status "available", stage
    received/tested, quantity reduced by active (unexpired) reservations.
  * Each slot holds one item. A listing or an owned row fills at most one slot.
  * Fit comes only from compat.check_build. A conflict discards the build.
    "needs_verification" checks (BIOS, DDR on dual boards, slots, ECC) are
    returned as provisional checks, never as a fit.
  * PSU and case are cost considerations only. They are never searched as
    listings. An owned free PSU or case is mentioned, not allocated.
  * Profit is reported only when every core slot is filled and the sale price
    comes from local sold builds or an operator estimate. A static-table sale
    estimate yields profit None with profit_status "unsupported_sale_evidence".

Ranking (lexicographic, best first)
  1. fewest missing core slots
  2. most owned core slots used (owned parts are already paid for)
  3. highest internal margin: conservative sale - listing cash - owned
     opportunity cost (market_value, else unit_cost) - build expenses -
     PSU/case allowances - placeholder budgets for missing slots
  4. fewest provisional checks, then lowest cash, then stable ids

Search is bounded: max_options options per slot per platform (owned first),
and at most node_limit evaluated combinations (search.truncated reports it).
"""

import compat
import inventory
import local_flip

VERSION = "shopping-plan-1"
CORE_SLOTS = ("gpu", "cpu", "mobo", "ram")
CONSIDERATION_SLOTS = ("psu", "case")
PROFIT_SOURCES = ("local_sales", "operator_estimate")
# DDR generation each platform's boards take. LGA1700 boards are DDR4 or DDR5.
PLATFORM_DDR = {"AM4": "DDR4", "AM5": "DDR5", "LGA1851": "DDR5", "LGA1700": "DDR4/DDR5",
                "LGA1200": "DDR4", "LGA1151-v2": "DDR4"}
_DDR_FALLBACK_PLATFORM = {"DDR4": "AM4", "DDR5": "AM5"}
_SOURCE_ORDER = {"owned": 0, "listing": 1}


def _c(x):
    return int(round(float(x or 0) * 100))


def _d(cents):
    return None if cents is None else round(cents / 100, 2)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ options

def _owned_options(items, now_dt):
    """Options from free owned stock, plus excluded rows with reasons."""
    usable = {it.get("id"): it for it in inventory.usable_stock(items, now=now_dt)}
    opts, excluded = [], []
    for it in items or []:
        cat = it.get("category")
        if cat not in CORE_SLOTS and cat not in CONSIDERATION_SLOTS:
            continue
        iid = it.get("id")
        if iid not in usable:
            excluded.append({"item_id": iid, "name": it.get("name") or "", "slot": cat,
                             "reason": _stock_exclusion(it, now_dt)})
            continue
        free = usable[iid]["quantity"]
        if cat == "ram":
            # quantity counts sticks; capacity_gb is per stick. Offer the
            # usual 2-stick kit and, when four are free, a 4-stick kit.
            counts = sorted({min(free, 2)} | ({4} if free >= 4 else set()))
        else:
            counts = [1]
        for qty in counts:
            part = inventory.compat_part({**it, "quantity": qty})
            unit = it.get("market_value") if it.get("market_value") is not None else it.get("unit_cost")
            opts.append({
                "slot": cat, "source": "owned", "ref": iid, "name": it.get("name") or "", "qty": qty,
                "part": part, "spec": compat.part_specs(cat, part),
                "cash_c": 0, "opportunity_c": _c(unit) * qty, "market_c": None,
                "cost_known": bool(it.get("cost_known", True)),
                "untested": (it.get("stage") or inventory.DEFAULT_STAGE) != "tested",
                "free_units": free,
            })
    return opts, excluded


def _stock_exclusion(item, now_dt):
    if (item.get("status") or "available") != "available":
        return f"Status is {item.get('status')}."
    stage = item.get("stage") or inventory.DEFAULT_STAGE
    if stage not in inventory.PLANNABLE_STAGES:
        return f"Stage is {stage}."
    if inventory.free_quantity(item, now=now_dt) <= 0:
        return "All units are reserved."
    return "Not usable."


def _listing_slot(listing):
    dd = listing.get("deal_decision") or {}
    parts = [p for p in listing.get("parts") or [] if isinstance(p, dict) and p.get("part")]
    cat = dd.get("part")
    if not cat:
        cats = {p["part"] for p in parts}
        cat = next(iter(cats)) if len(cats) == 1 else None
    match = next((p for p in parts if p["part"] == cat), {})
    model = dd.get("variant") or match.get("model") or listing.get("title") or ""
    return cat, model, dict(match.get("specs") or {})


def _delivered_cents(listing):
    dd = listing.get("deal_decision") or {}
    if dd.get("delivered_cents") is not None:
        return int(dd["delivered_cents"])
    if listing.get("price") is None or listing.get("shipping") is None:
        return None
    return _c(listing["price"]) + _c(listing["shipping"]) + _c(listing.get("tax"))


def _listing_id(listing):
    return str(listing.get("item_id") or listing.get("listing_url") or listing.get("title") or "")


def _listing_options(listings, now_dt):
    opts, excluded, seen = [], [], set()
    for l in listings or []:
        if not isinstance(l, dict):
            continue
        lid = _listing_id(l)
        cat, model, specs = _listing_slot(l)
        base = {"listing_id": lid, "title": l.get("title") or "", "slot": cat}
        if lid in seen:
            excluded.append({**base, "reason": "Duplicate listing."})
            continue
        seen.add(lid)
        ok, why = inventory.listing_recommendable(l, now_dt)
        if not ok:
            excluded.append({**base, "reason": why})
            continue
        if cat not in CORE_SLOTS:
            excluded.append({**base, "reason": "Not a GPU, CPU, motherboard or desktop RAM listing."})
            continue
        cash = _delivered_cents(l)
        if cash is None:
            excluded.append({**base, "reason": "Delivered cost unknown."})
            continue
        part = {"name": model, "specs": specs}
        dd = l.get("deal_decision") or {}
        opts.append({
            "slot": cat, "source": "listing", "ref": lid, "name": model, "title": l.get("title") or "",
            "url": l.get("listing_url") or "", "qty": 1, "part": part, "spec": compat.part_specs(cat, part),
            "cash_c": cash, "opportunity_c": cash, "market_c": dd.get("market_cents"),
            "expires_at": dd.get("expires_at"), "cost_known": True, "untested": True,
        })
    return opts, excluded


def _usable_alone(o):
    """Drop options that can never join a coherent desktop build."""
    s = o["spec"]
    if o["slot"] == "ram":
        if s.get("module_form") != "desktop":
            return "Laptop SO-DIMM memory does not fit desktop boards."
        if s.get("registered"):
            return "Registered/server memory does not work on consumer boards."
        if not s.get("ddr"):
            return "DDR generation unknown."
    if o["slot"] in ("cpu", "mobo") and not s.get("platform"):
        return "Socket unknown."
    if o["slot"] == "gpu" and not s.get("gpu_model"):
        return "GPU model unknown."
    return None


# ------------------------------------------------------------------ search

def _gpu_value_c(o):
    model = o["spec"].get("gpu_model") or ""
    return _c(local_flip.LOCAL_GPU_SALE_BASE.get(model, 0)) - o["cash_c"]


def _ranked(opts, limit):
    """Owned first, then listings by expected value, capped at limit."""
    def key(o):
        val = -_gpu_value_c(o) if o["slot"] == "gpu" else o["cash_c"]
        return (_SOURCE_ORDER[o["source"]], val, o["opportunity_c"], o["ref"], o["qty"])
    return sorted(opts, key=key)[:limit]


def _platforms(by_slot):
    plats = {o["spec"]["platform"] for s in ("cpu", "mobo") for o in by_slot.get(s, [])}
    if not plats:
        for o in by_slot.get("ram", []):
            if o["source"] == "owned" and o["spec"].get("ddr") in _DDR_FALLBACK_PLATFORM:
                plats.add(_DDR_FALLBACK_PLATFORM[o["spec"]["ddr"]])
    if not plats and by_slot.get("gpu"):
        plats.add("AM4")
    return sorted(p for p in plats if p in PLATFORM_DDR)


def _conflicts(chosen):
    parts = {s: o["part"] for s, o in chosen.items() if o}
    # required=("gpu",) keeps the display-output rule off while the GPU slot is
    # still open; a GPU is always part of the target build.
    return compat.check_build(parts, required=("gpu",))["status"] == compat.CONFLICT


def _search(by_slot, max_options, node_limit):
    stats = {"platforms": [], "combinations_evaluated": 0, "pruned_conflicts": 0, "truncated": False}
    found = []
    for plat in _platforms(by_slot):
        stats["platforms"].append(plat)
        ddr = PLATFORM_DDR[plat]
        cpus = _ranked([o for o in by_slot.get("cpu", []) if o["spec"]["platform"] == plat], max_options) + [None]
        mobos = _ranked([o for o in by_slot.get("mobo", []) if o["spec"]["platform"] == plat], max_options) + [None]
        rams = _ranked([o for o in by_slot.get("ram", []) if compat.ddr_compatible(o["spec"]["ddr"], ddr) is not False],
                       max_options) + [None]
        gpus = _ranked(by_slot.get("gpu", []), max_options) + [None]
        for cpu in cpus:
            for mobo in mobos:
                pair = {"cpu": cpu, "mobo": mobo}
                if cpu and mobo and _conflicts(pair):
                    stats["pruned_conflicts"] += 1
                    continue
                for ram in rams:
                    tri = {**pair, "ram": ram}
                    if ram and (cpu or mobo) and _conflicts(tri):
                        stats["pruned_conflicts"] += 1
                        continue
                    for gpu in gpus:
                        combo = {**tri, "gpu": gpu}
                        if not any(combo.values()):
                            continue
                        if stats["combinations_evaluated"] >= node_limit:
                            stats["truncated"] = True
                            return found, stats
                        stats["combinations_evaluated"] += 1
                        found.append((plat, combo))
    return found, stats


# ------------------------------------------------------------------ evaluation

def _placeholder_budget(slot, platform, gpu_spec):
    costs = local_flip.PART_COMPLETION_COSTS
    if slot == "cpu":
        return costs.get(f"cpu_{platform}", 88.0), f"{platform} CPU"
    if slot == "mobo":
        return costs.get(f"mobo_{platform}", 74.0), f"{platform} motherboard"
    if slot == "ram":
        if PLATFORM_DDR.get(platform) == "DDR5":
            return costs["ram_32_ddr5"], "32GB DDR5 kit (2x16GB)"
        return costs["ram_16_ddr4"], "16GB DDR4 kit (2x8GB)"
    if slot == "gpu":
        target, cost, _ = local_flip.TARGET_GPU_BY_PLATFORM_TIER.get((platform, "mid"), ("RTX 3060 TI", 215.0, 650))
        return cost, f"{target} or similar"
    if slot == "psu":
        cost, target = local_flip._psu_cost_for_wattage((gpu_spec or {}).get("min_psu_w") or 600)
        return cost, target
    return costs["case"], "ATX/mATX case"


def _provisional_kind(check):
    c = check["constraint"]
    if c == "cpu_board":
        return "bios" if "BIOS" in check["reason"] else "cpu_support"
    if c.startswith("memory"):
        return "memory"
    if c.startswith("psu"):
        return "psu"
    return "other"


def _considerations(gpu_spec, owned_by_slot):
    out, total = [], 0
    need_w = (gpu_spec or {}).get("min_psu_w") or 0
    for slot in CONSIDERATION_SLOTS:
        cost, target = _placeholder_budget(slot, "", gpu_spec)
        owned = None
        for o in owned_by_slot.get(slot, []):
            if slot == "psu" and need_w and (o["spec"].get("psu_w") or 0) < need_w:
                continue
            owned = o
            break
        if owned:
            note = f"You have {owned['name']} free. Confirm it suits this build; it is not reserved."
            if slot == "psu" and not owned["spec"].get("psu_w"):
                note = f"You have {owned['name']} free, wattage unknown. Confirm it covers the GPU; it is not reserved."
            out.append({"slot": slot, "target": target, "estimated_cost": 0.0, "owned_item_id": owned["ref"],
                        "owned_name": owned["name"], "note": note})
        else:
            if slot == "psu":
                note = (f"Budget for a new {target}" + (f"; the GPU needs at least {need_w}W." if need_w else ".")
                        + " Not searched as a listing.")
            else:
                note = "Budget for a case. Not searched as a listing."
            out.append({"slot": slot, "target": target, "estimated_cost": round(cost, 2), "owned_item_id": None,
                        "owned_name": None, "note": note})
            total += _c(cost)
    return out, total


def _slot_view(slot, o, platform, gpu_spec):
    if o is None:
        cost, target = _placeholder_budget(slot, platform, gpu_spec)
        return {"slot": slot, "source": "missing", "name": None, "target": target,
                "estimated_budget": round(cost, 2), "note": "No eligible listing or free owned part fits. Budget is an estimate, not a listing."}
    v = {"slot": slot, "source": o["source"], "name": o["name"], "qty": o["qty"], "cash": _d(o["cash_c"])}
    if o["source"] == "owned":
        v.update(item_id=o["ref"], opportunity_cost=_d(o["opportunity_c"]), cost_known=o["cost_known"],
                 untested=o["untested"])
    else:
        v.update(listing_id=o["ref"], title=o["title"], url=o["url"], delivered=_d(o["cash_c"]),
                 market=_d(o["market_c"]) if o["market_c"] is not None else None, expires_at=o["expires_at"])
    if slot == "ram":
        v.update(ddr=o["spec"].get("ddr") or None, ram_gb=o["spec"].get("ram_gb"), sticks=o["spec"].get("sticks"))
    elif slot in ("cpu", "mobo"):
        v["platform"] = o["spec"].get("platform") or None
        if slot == "mobo":
            v["chipset"] = o["spec"].get("chipset") or None
    else:
        v["gpu_model"] = o["spec"].get("gpu_model") or None
    return v


def _evaluate(platform, combo, ctx):
    parts = {s: o["part"] for s, o in combo.items() if o}
    fit = compat.check_build(parts, required=CORE_SLOTS)
    if fit["status"] == compat.CONFLICT:
        return None
    gpu = combo["gpu"]
    gpu_spec = gpu["spec"] if gpu else None
    missing = [s for s in CORE_SLOTS if combo[s] is None]
    owned = [s for s in CORE_SLOTS if combo[s] and combo[s]["source"] == "owned"]
    bought = [s for s in CORE_SLOTS if combo[s] and combo[s]["source"] == "listing"]

    provisional = [{"kind": _provisional_kind(c), "constraint": c["constraint"], "reason": c["reason"],
                    "parts": c["parts"]} for c in fit["checks"] if c["status"] == compat.NEEDS_VERIFICATION]
    if gpu_spec:
        need = gpu_spec.get("min_psu_w")
        provisional.append({"kind": "psu", "constraint": "psu_capacity", "parts": ["gpu", "psu"],
                            "reason": (f"{gpu_spec['gpu_model']} needs a PSU of at least {need}W with its power connectors."
                                       if need else "Confirm the PSU covers the GPU.")})
    for s in owned:
        if combo[s]["untested"]:
            provisional.append({"kind": "bench_test", "constraint": "owned_untested", "parts": [s],
                                "reason": f"Owned {combo[s]['name']} has not passed a bench test."})
    if bought:
        provisional.append({"kind": "bench_test", "constraint": "seller_claim", "parts": bought,
                            "reason": "Listings say the parts work. That is a seller claim. Bench test on receipt."})

    considerations, consider_c = _considerations(gpu_spec, ctx["owned_by_slot"])
    cash_c = sum(combo[s]["cash_c"] for s in bought)
    opportunity_c = sum(combo[s]["opportunity_c"] for s in owned)
    missing_c = sum(_c(_placeholder_budget(s, platform, gpu_spec)[0]) for s in missing)

    sale = None
    margin_c = None
    if gpu_spec:
        sale = local_flip.estimate_local_sale_range(
            gpu_spec["gpu_model"], platform=platform, region=ctx["region"], sold_builds=ctx["sold_builds"],
            operator_estimate=ctx["operator_sale_estimates"].get(gpu_spec["gpu_model"]), now=ctx["now_ts"])
        expenses = local_flip.estimate_build_expenses(sale["conservative"], ctx["expenses"])
        margin_c = _c(sale["conservative"]) - cash_c - opportunity_c - _c(expenses["total"]) - consider_c - missing_c
    else:
        expenses = None

    if missing:
        profit_status, profit = "incomplete_build", None
    elif sale and sale["source"] in PROFIT_SOURCES:
        profit_status, profit = "supported", _d(margin_c)
    else:
        profit_status, profit = "unsupported_sale_evidence", None
    unknown_cost = [s for s in owned if not combo[s]["cost_known"]]
    if profit is not None and unknown_cost:
        profit_status, profit = "unknown_owned_cost", None

    listing_ids = sorted(combo[s]["ref"] for s in bought)
    owned_ids = sorted(combo[s]["ref"] for s in owned)
    return {
        "platform": platform,
        "ddr": PLATFORM_DDR[platform],
        "status": "complete" if not missing else "partial",
        "slots": {s: _slot_view(s, combo[s], platform, gpu_spec) for s in CORE_SLOTS},
        "owned_slots": owned,
        "purchase_slots": bought,
        "missing_slots": missing,
        "listing_ids": listing_ids,
        "owned_item_ids": owned_ids,
        "fit": {"status": fit["status"], "verified": fit["verified"], "conflicts": fit["conflicts"],
                "provisional": provisional},
        "considerations": considerations,
        "economics": {
            "cash_for_listings": _d(cash_c),
            "owned_opportunity_cost": _d(opportunity_c),
            "missing_slot_budget": _d(missing_c),
            "considerations_budget": _d(consider_c),
            "total_outlay": _d(cash_c + missing_c + consider_c),
            "sale_estimate": None if not sale else {
                "source": sale["source"], "reliable": sale["reliable"], "label": sale["label"],
                "conservative": sale["conservative"], "median": sale["median"],
                "sample_count": sale["sample_count"], "days_to_sell": sale["days_to_sell"]},
            "expenses": expenses,
            "profit": profit,
            "profit_status": profit_status,
            "unknown_cost_slots": unknown_cost,
        },
        "_rank": (len(missing), -len(owned), -(margin_c if margin_c is not None else -10**12),
                  len(provisional), cash_c, tuple(listing_ids), tuple(owned_ids)),
    }


# ------------------------------------------------------------------ public

def recommend_build(listings, inventory_items, *, now=None, sold_builds=None, operator_sale_estimates=None,
                    region="", expenses=None, max_options=6, node_limit=5000, alternatives=2):
    """
    Recommend one coherent GPU + CPU + motherboard + desktop RAM build.

    listings: scanned listings carrying deal_decision (deal_decision.apply()).
    inventory_items: inventory rows (inventory.load_inventory()). Not modified.
    now: datetime or epoch seconds; defaults to the current UTC time.
    sold_builds: rows from inventory.load_builds(). None reads data/builds.json
      (read-only) through local_flip. Pass [] for no local sale evidence.
    operator_sale_estimates: {gpu_model: dollars} sale estimates.
    Returns the JSON-safe dict described in docs/shopping-plan.md.
    """
    now_dt = inventory._now_utc(now)
    owned, excluded_stock = _owned_options(inventory_items, now_dt)
    listed, excluded_listings = _listing_options(listings, now_dt)

    by_slot, owned_by_slot = {}, {}
    for o in owned + listed:
        if o["slot"] in CONSIDERATION_SLOTS:
            owned_by_slot.setdefault(o["slot"], []).append(o)
            continue
        why = _usable_alone(o)
        if why:
            if o["source"] == "owned":
                excluded_stock.append({"item_id": o["ref"], "name": o["name"], "slot": o["slot"], "reason": why})
            else:
                excluded_listings.append({"listing_id": o["ref"], "title": o["title"], "slot": o["slot"], "reason": why})
            continue
        by_slot.setdefault(o["slot"], []).append(o)
    # One RAM row may yield two kit sizes; report its exclusion once.
    excluded_stock = list({(e["item_id"], e["reason"]): e for e in excluded_stock}.values())

    if sold_builds is None:
        try:
            sold_builds = inventory.load_builds()
        except Exception:
            sold_builds = []
    combos, stats = _search(by_slot, max(1, int(max_options)), max(1, int(node_limit)))
    ctx = {"region": region or "", "sold_builds": sold_builds, "operator_sale_estimates": operator_sale_estimates or {},
           "expenses": expenses, "now_ts": now_dt.timestamp(), "owned_by_slot": owned_by_slot}
    builds = [b for b in (_evaluate(p, c, ctx) for p, c in combos) if b]
    builds.sort(key=lambda b: b["_rank"])

    picked, seen = [], set()
    for b in builds:
        sig = (tuple(b["listing_ids"]), tuple(b["owned_item_ids"]), b["platform"])
        if sig in seen:
            continue
        seen.add(sig)
        picked.append(b)
        if len(picked) > max(0, int(alternatives)):
            break
    for b in picked:
        b.pop("_rank")

    stats.update(listing_options=sum(1 for v in by_slot.values() for o in v if o["source"] == "listing"),
                 owned_options=sum(1 for v in by_slot.values() for o in v if o["source"] == "owned"),
                 candidates=len(builds), max_options=int(max_options), node_limit=int(node_limit))
    best = picked[0] if picked else None
    return {
        "version": VERSION,
        "generated_at": _iso(now_dt),
        "status": best["status"] if best else "empty",
        "recommendation": best,
        "alternatives": picked[1:],
        "excluded_listings": excluded_listings,
        "excluded_stock": excluded_stock,
        "search": stats,
        "notes": [
            "Read-only plan. Nothing is reserved or bought.",
            "Fit comes from compat.check_build; provisional checks are not confirmed fits.",
            "PSU and case are budgeted, not searched.",
        ],
    }
