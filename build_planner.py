"""
Build planner: which purchases unlock sellable PCs from the stock you have.

plan_builds() enumerates feasible builds from unreserved received/tested stock
plus eligible eBay listings (inventory.listing_recommendable), prunes
compatibility conflicts early with compat.check_build, prices each build with
local_flip's conservative local sale range and expenses, then selects a set
of builds under unit quantities, cash budget, build count and demand caps.

Owned parts count at actual cost for accounting (accounting_profit). The
selection uses decision_profit, which charges an owned part at its loose
market_value when the operator recorded one, so a part that sells better loose
is not consumed by a weak build.

Each purchase is credited with its incremental value: best plan profit with
the listing minus best plan profit without it, never the whole build profit.
Missing slots that no listing fills become next_missing entries with the
maximum delivered price that still meets the target profit and the reason each
cheaper alternative failed.

Search is bounded: at most `max_options` options per core slot per platform,
`max_candidates` builds enter selection, and selection stops after
`node_limit` nodes (search["truncated"] reports it). Support parts (PSU, case,
cooler, storage) are chosen greedily per build, once with owned stock and once
as purchases, so two builds never deadlock on one owned case.
"""

import hashlib

import compat
import config
import inventory
import local_flip

SLOTS = ("cpu", "mobo", "ram", "gpu", "psu", "case", "cooler", "storage")
CORE = ("cpu", "mobo", "ram", "gpu")
SUPPORT = ("psu", "case", "cooler", "storage")
LISTING_LEAD_DAYS = 5.0
BUILD_DAYS = 1.0
_PLATFORM_DDR = {"AM4": "DDR4", "AM5": "DDR5", "LGA1851": "DDR5", "LGA1700": "DDR4/DDR5",
                 "LGA1200": "DDR4", "LGA1151-v2": "DDR4"}


def _c(x):
    return int(round(float(x or 0) * 100))


# ------------------------------------------------------------------ options

def _stock_group_key(it):
    specs = sorted((k, str(v)) for k, v in (it.get("specs") or {}).items())
    raw = repr((it.get("category"), (it.get("name") or "").strip().lower(), _c(it.get("unit_cost")),
                it.get("market_value"), it.get("stage") or inventory.DEFAULT_STAGE, bool(it.get("cost_known", True)),
                it.get("platform"), it.get("ram_type"), it.get("capacity_gb"), specs))
    return "grp-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def _stock_options(items):
    """
    One option per group of interchangeable shelf rows (same part, cost, stage
    and specs), so ten identical sticks do not create ten candidate builds.
    Returns (options, {group_ref: free units}, {group_ref: [[item_id, units], ...]}).
    """
    groups, pool, rows = {}, {}, {}
    for it in items:
        cat = it.get("category")
        if cat not in SLOTS or it["quantity"] <= 0:
            continue
        ref = _stock_group_key(it)
        pool[ref] = pool.get(ref, 0) + it["quantity"]
        rows.setdefault(ref, []).append([it["id"], it["quantity"]])
        groups.setdefault(ref, it)
    opts = []
    for ref, it in groups.items():
        cat = it["category"]
        qty = min(2, pool[ref]) if cat == "ram" else 1
        part = inventory.compat_part({**it, "quantity": qty})
        acct = _c(it.get("unit_cost")) * qty
        mv = it.get("market_value")
        decision = _c(mv) * qty if mv is not None else acct
        opts.append({
            "slot": cat, "source": "stock", "ref": ref, "name": it.get("name") or "", "qty": qty,
            "part": part, "spec": compat.part_specs(cat, part), "accounting_c": acct, "decision_c": decision,
            "cash_c": 0, "market_c": None, "cost_known": bool(it.get("cost_known", True)), "has_mv": mv is not None,
            "untested": (it.get("stage") or inventory.DEFAULT_STAGE) != "tested",
        })
    return opts, pool, rows


def _listing_slot(listing):
    dd = listing.get("deal_decision") or {}
    cat = dd.get("part")
    parts = [p for p in listing.get("parts") or [] if p.get("part") and p.get("model")]
    if not cat:
        cats = {p["part"] for p in parts}
        cat = next(iter(cats)) if len(cats) == 1 else None
    model = dd.get("variant") or next((p["model"] for p in parts if p["part"] == cat), "") or listing.get("title") or ""
    specs = next((p.get("specs") or {} for p in parts if p["part"] == cat), {})
    return cat, model, specs


def _delivered_cents(listing):
    dd = listing.get("deal_decision") or {}
    if dd.get("delivered_cents") is not None:
        return int(dd["delivered_cents"])
    if listing.get("shipping") is None or listing.get("price") is None:
        return None
    return _c(listing.get("price")) + _c(listing.get("shipping")) + _c(listing.get("tax"))


def _listing_options(listings, now):
    opts, rejected = [], []
    for l in listings or []:
        lid = str(l.get("item_id") or l.get("listing_url") or l.get("title") or "")
        ok, why = inventory.listing_recommendable(l, now)
        cat, model, specs = _listing_slot(l)
        base = {"listing_id": lid, "title": l.get("title") or "", "slot": cat}
        if not ok:
            rejected.append({**base, "reason": why})
            continue
        if cat not in SLOTS:
            rejected.append({**base, "reason": "Listing is not a single build component."})
            continue
        cash = _delivered_cents(l)
        if cash is None:
            rejected.append({**base, "reason": "Delivered cost unknown."})
            continue
        part = {"name": model, "specs": specs}
        if cat == "ram":
            spec = compat.part_specs("ram", part)
            if spec.get("sticks") is None:
                part["specs"] = {**specs}
        dd = l.get("deal_decision") or {}
        opts.append({
            "slot": cat, "source": "listing", "ref": lid, "name": model, "title": l.get("title") or "",
            "url": l.get("listing_url") or "", "qty": 1, "part": part, "spec": compat.part_specs(cat, part),
            "accounting_c": cash, "decision_c": cash, "cash_c": cash, "market_c": dd.get("market_cents"),
            "cost_known": True, "untested": True,
        })
    return opts, rejected


def _placeholder(slot, platform, gpu_spec=None):
    costs = local_flip.PART_COMPLETION_COSTS
    if slot == "cpu":
        cost, target = costs.get(f"cpu_{platform}", 88.0), f"{platform} CPU"
    elif slot == "mobo":
        cost, target = costs.get(f"mobo_{platform}", 74.0), f"{platform} motherboard"
    elif slot == "ram":
        ddr5 = _PLATFORM_DDR.get(platform) == "DDR5"
        cost = costs["ram_32_ddr5"] if ddr5 else costs["ram_16_ddr4"]
        target = "32GB DDR5 kit (2x16GB)" if ddr5 else "16GB DDR4 kit (2x8GB)"
    elif slot == "gpu":
        target, cost, _ = local_flip.TARGET_GPU_BY_PLATFORM_TIER.get((platform, "mid"), ("RTX 3060 TI", 215.0, 650))
    elif slot == "psu":
        cost, target = local_flip._psu_cost_for_wattage((gpu_spec or {}).get("min_psu_w") or 600)
    elif slot == "case":
        cost, target = costs["case"], "ATX/mATX case"
    elif slot == "cooler":
        cost, target = costs["cooler"], "Tower air cooler"
    else:
        cost, target = costs["nvme"], "1TB NVMe SSD"
    c = _c(cost)
    return {"slot": slot, "source": "placeholder", "ref": f"buy:{slot}", "name": target, "qty": 1,
            "part": None, "spec": {}, "accounting_c": c, "decision_c": c, "cash_c": c,
            "market_c": None, "cost_known": True, "untested": False}


# ------------------------------------------------------------------ enumeration

def _platforms(options):
    plats = set()
    for o in options:
        if o["slot"] in ("cpu", "mobo") and o["spec"].get("platform"):
            plats.add(o["spec"]["platform"])
    for o in options:
        if o["slot"] == "ram" and o["source"] == "stock" and not plats:
            ddr = o["spec"].get("ddr")
            plats.add("AM5" if ddr == "DDR5" else "AM4")
        if o["slot"] == "gpu" and not plats:
            tier = compat.parse_gpu_specs(o["spec"].get("gpu_model") or "").get("gpu_tier") or "mid"
            plats.add(local_flip.PLATFORM_BUNDLE_FOR_GPU_TIER.get(tier, local_flip.PLATFORM_BUNDLE_FOR_GPU_TIER["mid"])[0])
    return sorted(p for p in plats if p in _PLATFORM_DDR)


def _ranked(opts, limit):
    stock = sorted((o for o in opts if o["source"] == "stock"), key=lambda o: o["decision_c"])
    lst = sorted((o for o in opts if o["source"] == "listing"), key=lambda o: o["cash_c"])
    return (stock + lst)[:limit]


def _parts_of(components):
    return {s: o["part"] for s, o in components.items() if o["source"] != "placeholder"}


def _conflicts(components):
    return compat.check_build(_parts_of(components), required=SLOTS)["status"] == compat.CONFLICT


def _pick_support(components, by_slot, use_stock, exclude=frozenset(), any_listing=False):
    out = dict(components)
    for slot in SUPPORT:
        choices = [o for o in by_slot.get(slot, [])
                   if (use_stock or o["source"] != "stock") and o["ref"] not in exclude]
        fallback = _placeholder(slot, "", out["gpu"]["spec"] if out["gpu"]["source"] != "placeholder" else None)
        fits = [o for o in _ranked(choices, 50) if not _conflicts({**out, slot: o})]
        owned = [o for o in fits if o["source"] == "stock"]
        bought = [o for o in fits if o["source"] == "listing" and (any_listing or o["cash_c"] <= fallback["cash_c"])]
        out[slot] = owned[0] if owned else (bought[0] if bought else fallback)
    return out


def _support_variants(core, by_slot, limit):
    """
    Support-part fills for one core combo: greedy with owned stock, then again
    excluding the owned units already picked (so a second build can use the
    second owned case), then with any fitting listing in place of the
    placeholder estimate, then with purchases only.
    """
    out, exclude = [], set()
    for _ in range(max(1, limit)):
        comp = _pick_support(core, by_slot, True, frozenset(exclude))
        out.append(comp)
        picked = {comp[s]["ref"] for s in SUPPORT if comp[s]["source"] == "stock"}
        if not picked:
            break
        exclude |= picked
    out.append(_pick_support(core, by_slot, True, any_listing=True))
    out.append(_pick_support(core, by_slot, False))
    return out


def _enumerate(options, max_options, support_variants=3):
    by_slot = {}
    for o in options:
        by_slot.setdefault(o["slot"], []).append(o)
    stats = {"combinations_evaluated": 0, "pruned_conflicts": 0}
    seen = {}
    for plat in _platforms(options):
        ddr = _PLATFORM_DDR[plat]
        cpus = _ranked([o for o in by_slot.get("cpu", []) if o["spec"].get("platform") == plat], max_options)
        mobos = _ranked([o for o in by_slot.get("mobo", []) if o["spec"].get("platform") == plat], max_options)
        rams = _ranked([o for o in by_slot.get("ram", []) if compat.ddr_compatible(o["spec"].get("ddr"), ddr) is not False], max_options)
        gpus = _ranked(by_slot.get("gpu", []), max_options)
        for cpu in cpus + [_placeholder("cpu", plat)]:
            for mobo in mobos + [_placeholder("mobo", plat)]:
                pair = {"cpu": cpu, "mobo": mobo}
                if _conflicts(pair):
                    stats["pruned_conflicts"] += 1
                    continue
                for ram in rams + [_placeholder("ram", plat)]:
                    tri = {**pair, "ram": ram}
                    if ram["source"] != "placeholder" and _conflicts(tri):
                        stats["pruned_conflicts"] += 1
                        continue
                    for gpu in gpus + [_placeholder("gpu", plat)]:
                        core = {**tri, "gpu": gpu}
                        if all(o["source"] == "placeholder" for o in core.values()):
                            continue
                        stats["combinations_evaluated"] += 1
                        for comp in _support_variants(core, by_slot, support_variants):
                            key = _build_key(plat, comp)
                            if key not in seen:
                                seen[key] = (plat, comp)
    return list(seen.values()), stats


def _build_key(platform, components):
    raw = platform + "|" + "|".join(f"{s}={components[s]['source']}:{components[s]['ref']}" for s in SLOTS)
    return "plan-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# ------------------------------------------------------------------ evaluation

def _replacement_capped(platform, comp):
    """Owned part without a recorded market_value: decision cost is at most its replacement estimate."""
    out = {}
    gpu_spec = comp["gpu"]["spec"] if comp["gpu"]["source"] != "placeholder" else None
    for slot, o in comp.items():
        if o["source"] == "stock" and not o.get("has_mv"):
            repl = _placeholder(slot, platform, gpu_spec)["cash_c"]
            if slot == "ram":
                repl = repl * o["qty"] // 2
            if repl < o["decision_c"]:
                o = {**o, "decision_c": repl}
        out[slot] = o
    return out


def _evaluate(platform, comp, ctx):
    fit = compat.check_build(_parts_of(comp), required=SLOTS)
    if fit["status"] == compat.CONFLICT:
        return None
    comp = _replacement_capped(platform, comp)
    gpu = comp["gpu"]
    gpu_model = gpu["spec"].get("gpu_model") if gpu["source"] != "placeholder" else gpu["name"]
    sale = local_flip.estimate_local_sale_range(
        gpu_model, platform=platform, region=ctx["region"], sold_builds=ctx["sold_builds"],
        operator_estimate=ctx["operator_sale_estimates"].get(gpu_model or ""), now=ctx["now_ts"],
    )
    expenses = local_flip.estimate_build_expenses(sale["conservative"], ctx["expenses"])
    sale_c, exp_c = _c(sale["conservative"]), _c(expenses["total"])
    acct = sum(o["accounting_c"] for o in comp.values())
    decision = sum(o["decision_c"] for o in comp.values())
    cash = sum(o["cash_c"] for o in comp.values())
    placeholders = [s for s in SLOTS if comp[s]["source"] == "placeholder"]
    buys = [s for s in SLOTS if comp[s]["source"] == "listing"]
    stock_units = {}
    for o in comp.values():
        if o["source"] == "stock":
            stock_units[o["ref"]] = stock_units.get(o["ref"], 0) + o["qty"]
    return {
        "key": _build_key(platform, comp),
        "platform": platform,
        "gpu_model": gpu_model,
        "components": {s: _component_view(o) for s, o in comp.items()},
        "_comp": comp,
        "fit": fit,
        "completes_build": fit["verified"] and not placeholders,
        "placeholders": placeholders,
        "untested_parts": [s for s in SLOTS if comp[s]["source"] == "stock" and comp[s]["untested"]],
        "unknown_cost_parts": [s for s in SLOTS if not comp[s]["cost_known"]],
        "sale": sale,
        "expenses": expenses,
        "cash_needed": cash / 100,
        "accounting_cost": acct / 100,
        "accounting_profit": (sale_c - acct - exp_c) / 100,
        "decision_profit": (sale_c - decision - exp_c) / 100,
        "profit_c": sale_c - decision - exp_c,
        "cash_c": cash,
        "sale_c": sale_c,
        "expenses_c": exp_c,
        "days_to_cash": sale["days_to_sell"] + BUILD_DAYS + (LISTING_LEAD_DAYS if (placeholders or buys) else 0.0),
        "labor_hours": expenses["labor_hours"],
        "owned_units_used": sum(stock_units.values()),
        "_stock": stock_units,
        "_listings": {comp[s]["ref"] for s in buys},
    }


def _component_view(o):
    v = {"source": o["source"], "name": o["name"], "qty": o["qty"], "cost": o["decision_c"] / 100,
         "accounting_cost": o["accounting_c"] / 100, "cash": o["cash_c"] / 100}
    if o["source"] == "stock":
        v.update(stock_group=o["ref"], untested=o["untested"], cost_known=o["cost_known"])
    elif o["source"] == "listing":
        v.update(listing_id=o["ref"], title=o.get("title", ""), url=o.get("url", ""))
    else:
        v.update(target=o["name"], estimated=True)
    return v


# ------------------------------------------------------------------ selection

def _select(pool, free_stock, cash_budget_c, max_builds, demand, node_limit):
    """
    Bounded branch and bound over candidate builds. A candidate made only of
    pooled stock and placeholders may be chosen more than once while units last.
    """
    best = {"score": (0, 0, 0, 0), "chosen": []}
    nodes = [0]
    cap = max_builds if max_builds is not None else 10 ** 6

    def repeats(b):
        if b["_listings"]:
            return 1
        n = min((free_stock.get(r, 0) // q for r, q in b["_stock"].items()), default=cap)
        return max(0, min(n, cap))

    suffix = [0] * (len(pool) + 1)
    for i in range(len(pool) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + max(0, pool[i]["profit_c"]) * repeats(pool[i])

    def score(chosen):
        return (sum(b["profit_c"] for b in chosen), -sum(b["days_to_cash"] for b in chosen),
                sum(b["owned_units_used"] for b in chosen), -sum(b["labor_hours"] for b in chosen))

    def feasible(b, used_stock, used_listings, cash, count_by_gpu):
        if any(used_stock.get(i, 0) + q > free_stock.get(i, 0) for i, q in b["_stock"].items()):
            return False
        if b["_listings"] & used_listings:
            return False
        if cash_budget_c is not None and cash + b["cash_c"] > cash_budget_c:
            return False
        limit = (demand or {}).get(b["gpu_model"] or "")
        if limit is not None and count_by_gpu.get(b["gpu_model"], 0) >= limit:
            return False
        return True

    def dfs(i, chosen, used_stock, used_listings, cash, count_by_gpu):
        nodes[0] += 1
        s = score(chosen)
        if s > best["score"]:
            best["score"], best["chosen"] = s, list(chosen)
        if i >= len(pool) or nodes[0] >= node_limit or len(chosen) >= cap:
            return
        if s[0] + suffix[i] < best["score"][0]:
            return
        b = pool[i]
        if feasible(b, used_stock, used_listings, cash, count_by_gpu):
            for k, q in b["_stock"].items():
                used_stock[k] = used_stock.get(k, 0) + q
            count_by_gpu[b["gpu_model"]] = count_by_gpu.get(b["gpu_model"], 0) + 1
            chosen.append(b)
            # Stay on i: the same pooled build may be chosen again.
            dfs(i, chosen, used_stock, used_listings | b["_listings"], cash + b["cash_c"], count_by_gpu)
            chosen.pop()
            count_by_gpu[b["gpu_model"]] -= 1
            for k, q in b["_stock"].items():
                used_stock[k] -= q
        dfs(i + 1, chosen, used_stock, used_listings, cash, count_by_gpu)

    dfs(0, [], {}, set(), 0, {})
    return best["chosen"], best["score"][0], nodes[0] >= node_limit


def _assign_rows(chosen, rows):
    """Turn pooled stock picks into concrete inventory rows, in shelf order."""
    left = {ref: [list(r) for r in rs] for ref, rs in rows.items()}
    out = []
    for b in chosen:
        allocs = {}
        per_slot = {}
        for slot in SLOTS:
            o = b["_comp"][slot]
            if o["source"] != "stock":
                continue
            need, taken = o["qty"], []
            for r in left[o["ref"]]:
                if need <= 0:
                    break
                n = min(need, r[1])
                if n:
                    taken.append({"id": r[0], "qty": n})
                    r[1] -= n
                    need -= n
                    allocs[r[0]] = allocs.get(r[0], 0) + n
            per_slot[slot] = taken
        out.append((per_slot, [{"id": i, "qty": q} for i, q in allocs.items()]))
    return out


# ------------------------------------------------------------------ explanations

def _alternatives(build, slot, ceiling_c, listing_opts, rejected, taken):
    out = []
    comp = build["_comp"]
    for o in sorted((o for o in listing_opts if o["slot"] == slot), key=lambda o: o["cash_c"]):
        trial = {**comp, slot: o}
        fit = compat.check_build(_parts_of(trial), required=SLOTS)
        if fit["status"] == compat.CONFLICT:
            reason = fit["conflicts"][0]
        elif o["cash_c"] > ceiling_c:
            reason = f"Delivered ${o['cash_c'] / 100:.2f} is above the ${ceiling_c / 100:.2f} build limit."
        elif o["ref"] in taken:
            reason = "Already used by another planned build."
        else:
            reason = "Fits, but a different set of builds earns more."
        out.append({"listing_id": o["ref"], "title": o.get("title", ""), "delivered": o["cash_c"] / 100, "reason": reason})
    for r in rejected:
        if r.get("slot") == slot:
            out.append({"listing_id": r["listing_id"], "title": r["title"], "delivered": None, "reason": r["reason"]})
    return out[:8]


def _public(b):
    return {k: v for k, v in b.items() if not k.startswith("_") and not k.endswith("_c")}


# ------------------------------------------------------------------ entry point

def plan_builds(items, listings=(), cash_budget=None, max_builds=None, target_profit=None, sold_builds=None,
                operator_sale_estimates=None, region="", expenses=None, demand=None, now=None,
                max_options=6, max_candidates=120, node_limit=20000):
    """
    Plan builds from shelf stock and eligible eBay listings.

    items: inventory rows (inventory.load_inventory()). Only received/tested,
      unreserved units are used.
    listings: scanned listings. Only those passing inventory.listing_recommendable
      (deal_decision.eligible True and unexpired ISO UTC expires_at) are used.
      deal_decision.part / variant / delivered_cents / market_cents are read
      when present.
    cash_budget: dollars available for purchases (listings and placeholder
      parts) across all selected builds. None = unlimited.
    max_builds: cap on selected builds. demand: {gpu_model: max builds}.
    target_profit: minimum decision_profit per build (default
      config.MIN_LOCAL_FLIP_PROFIT); also sets next_missing ceilings.
    sold_builds / region / operator_sale_estimates ({gpu_model: dollars}):
      evidence for local_flip.estimate_local_sale_range.
    expenses: overrides for local_flip.DEFAULT_BUILD_EXPENSES.

    Each selected build carries "key" (stable per plan, use it as the
    stock.reserve build_key), "components" {slot: {source, name, qty, cost,
    item_id, allocations | listing_id | target}}, "reserve_allocations"
    (pass straight to stock.reserve), "fit", "completes_build", "placeholders",
    "untested_parts", "sale", "expenses", "accounting_profit",
    "decision_profit", "cash_needed" and "days_to_cash".

    Returns {
      "builds": [selected build], "total_profit", "cash_required",
      "purchases": [{"listing_id","title","slot","delivered","build_key",
                     "incremental_profit","completes_build","max_delivered",
                     "binding","leaves_missing"}],
      "next_missing": [{"build_key","slot","target","estimated_budget",
                        "max_delivered","binding","alternatives"}],
      "rejected_candidates": [{"listing_id","title","slot","reason"}],
      "search": {"platforms","combinations_evaluated","pruned_conflicts",
                 "candidates","nodes_truncated"},
    }
    """
    now_dt = inventory._now_utc(now)
    target_c = _c(config.MIN_LOCAL_FLIP_PROFIT if target_profit is None else target_profit)
    ctx = {"region": region or "", "sold_builds": sold_builds, "operator_sale_estimates": operator_sale_estimates or {},
           "expenses": expenses, "now_ts": now_dt.timestamp()}

    stock_opts, free_stock, stock_rows = _stock_options(inventory.usable_stock(items, now=now_dt))
    listing_opts, rejected = _listing_options(listings, now_dt)
    options = stock_opts + listing_opts
    raw, stats = _enumerate(options, max_options)

    evaluated = [b for b in (_evaluate(p, c, ctx) for p, c in raw) if b]
    stats["pruned_conflicts"] += len(raw) - len(evaluated)
    budget_c = None if cash_budget is None else _c(cash_budget)

    def best(exclude_listing=None):
        cands = sorted((b for b in evaluated if b["profit_c"] >= target_c
                        and not (exclude_listing and exclude_listing in b["_listings"])),
                       key=lambda b: (-b["profit_c"], b["days_to_cash"], -b["owned_units_used"]))[:max_candidates]
        return (cands, *_select(cands, free_stock, budget_c, max_builds, demand, node_limit))

    cands, picked, total_c, truncated = best()

    # Concrete instances: unique keys and real inventory rows per selected build.
    chosen, seen_keys = [], {}
    for b, (per_slot, allocs) in zip(picked, _assign_rows(picked, stock_rows)):
        n = seen_keys[b["key"]] = seen_keys.get(b["key"], 0) + 1
        inst = {**b, "key": b["key"] if n == 1 else f"{b['key']}-{n}", "reserve_allocations": allocs,
                "components": {s: dict(v) for s, v in b["components"].items()}}
        for slot, taken in per_slot.items():
            inst["components"][slot]["allocations"] = taken
            inst["components"][slot]["item_id"] = taken[0]["id"] if taken else None
        chosen.append(inst)

    used_listings = set().union(*(b["_listings"] for b in chosen)) if chosen else set()
    purchases = []
    for b in chosen:
        for slot in SLOTS:
            o = b["_comp"][slot]
            if o["source"] != "listing":
                continue
            _, _, without_c, _ = best(o["ref"])
            other_c = sum(x["decision_c"] for s, x in b["_comp"].items() if s != slot)
            ceil = local_flip.part_price_ceiling(b["sale_c"], other_c, b["expenses_c"], target_c, market_cents=o["market_c"])
            purchases.append({
                "listing_id": o["ref"], "title": o.get("title", ""), "url": o.get("url", ""), "slot": slot,
                "delivered": o["cash_c"] / 100, "build_key": b["key"],
                "incremental_profit": (total_c - without_c) / 100,
                "completes_build": b["completes_build"],
                "max_delivered": ceil["max_delivered_cents"] / 100, "binding": ceil["binding"],
                "leaves_missing": list(b["placeholders"]),
            })

    next_missing = []
    for b in chosen:
        for slot in b["placeholders"]:
            o = b["_comp"][slot]
            other_c = sum(x["decision_c"] for s, x in b["_comp"].items() if s != slot)
            ceil = local_flip.part_price_ceiling(b["sale_c"], other_c, b["expenses_c"], target_c)
            next_missing.append({
                "build_key": b["key"], "slot": slot, "target": o["name"], "estimated_budget": o["cash_c"] / 100,
                "max_delivered": ceil["max_delivered_cents"] / 100, "binding": ceil["binding"],
                "alternatives": _alternatives(b, slot, ceil["max_delivered_cents"], listing_opts, rejected, used_listings),
            })
    next_missing.sort(key=lambda m: (m["slot"] not in CORE, -m["max_delivered"]))

    unused = [o for o in listing_opts if o["ref"] not in used_listings]
    for o in unused:
        in_any = any(o["ref"] in b["_listings"] for b in evaluated)
        reason = ("Does not add profit to the best plan." if in_any
                  else "No compatible, profitable build uses it.")
        rejected.append({"listing_id": o["ref"], "title": o.get("title", ""), "slot": o["slot"], "reason": reason})

    return {
        "builds": [_public(b) for b in chosen],
        "total_profit": total_c / 100,
        "cash_required": sum(b["cash_c"] for b in chosen) / 100,
        "purchases": purchases,
        "next_missing": next_missing,
        "rejected_candidates": rejected,
        "search": {"platforms": sorted({p for p, _ in raw}), **stats, "candidates": len(cands),
                   "nodes_truncated": truncated},
    }
