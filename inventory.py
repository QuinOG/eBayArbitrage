"""
Personal PC parts inventory, build suggester, and live eBay purchase matcher.

Stores owned parts in data/inventory.json and recommends:
  1. Concrete PC builds you can assemble from your current shelf (including
     splitting multi-stick RAM kits across multiple local-flip builds).
  2. Specific eBay scanner listings that pair directly with parts you already own
     (for example, DDR4 CPU+Mobo combos with no RAM when you own DDR4 sticks).
"""

import json
import math
import os
import re
import threading
import time
import uuid

import compat
import local_flip

INVENTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "inventory.json")
BUILDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "builds.json")
_LOCK = threading.RLock()

CATEGORIES = ("ram", "cpu", "mobo", "gpu", "storage", "psu", "case", "cooler", "other")
CATEGORY_LABELS = {
    "ram": "RAM",
    "cpu": "CPU",
    "mobo": "Motherboard",
    "gpu": "GPU",
    "storage": "Storage",
    "psu": "PSU",
    "case": "Case",
    "cooler": "Cooler",
    "other": "Other",
}


def detect_specs(category, name, explicit_platform="", explicit_ram_type="", explicit_capacity_gb=None):
    """Infer platform/socket, DDR generation, per-stick capacity, and speed using compat.py."""
    t = (name or "").upper()
    parsed = compat.detect_specs(name or "", category=category)
    platform = (explicit_platform or "").strip().upper() or parsed.get("platform") or ""
    ram_type = (explicit_ram_type or "").strip().upper()
    if not ram_type:
        ddr = parsed.get("ddr") or ""
        if ddr in ("DDR3", "DDR4", "DDR5"):
            ram_type = ddr
        elif ddr == "DDR4/DDR5":
            ram_type = "DDR5" if "DDR5" in t else ("DDR4" if "DDR4" in t else "")

    cap_gb = explicit_capacity_gb
    speed_mhz = None
    if category == "ram":
        if cap_gb is None:
            m_cap = re.search(r"(\d{1,3})\s*GB", t)
            if m_cap:
                cap_gb = int(m_cap.group(1))
        m_spd = re.search(r"\b(2133|2400|2666|2933|3000|3200|3600|4000|4800|5200|5600|6000|6400)\b", t)
        if m_spd:
            speed_mhz = int(m_spd.group(1))

    return {
        "platform": platform,
        "ram_type": ram_type,
        "capacity_gb": cap_gb,
        "speed_mhz": speed_mhz,
        "gpu_model": parsed.get("gpu_model") or "",
    }


def _default_items():
    return []


def load_inventory(path=None):
    path = INVENTORY_FILE if path is None else path
    with _LOCK:
        if not os.path.exists(path):
            return _default_items()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def save_inventory(items, path=None):
    path = INVENTORY_FILE if path is None else path
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, path)


def normalize_item(body, existing_id=None):
    category = str(body.get("category") or "").strip().lower()
    if category not in CATEGORIES:
        raise ValueError(f"Choose a valid category: {', '.join(CATEGORIES)}.")
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 200:
        raise ValueError("Enter a part name under 200 characters.")
    try:
        quantity = int(body.get("quantity", 1))
    except (TypeError, ValueError):
        raise ValueError("Quantity must be a whole number of 1 or more.")
    if quantity < 1 or quantity > 999:
        raise ValueError("Quantity must be between 1 and 999.")
    try:
        unit_cost = float(body.get("unit_cost") or 0.0)
    except (TypeError, ValueError):
        raise ValueError("Unit cost must be a number of 0 or more.")
    if not math.isfinite(unit_cost) or unit_cost < 0 or unit_cost > 100000:
        raise ValueError("Unit cost must be a finite number of 0 or more.")

    cap_raw = body.get("capacity_gb")
    cap_gb = None
    if cap_raw not in (None, ""):
        try:
            cap_gb = int(cap_raw)
        except (TypeError, ValueError):
            raise ValueError("Capacity (GB) must be a whole number.")

    specs = detect_specs(
        category,
        name,
        explicit_platform=body.get("platform", ""),
        explicit_ram_type=body.get("ram_type", ""),
        explicit_capacity_gb=cap_gb,
    )
    notes = str(body.get("notes") or "").strip()[:400]
    return {
        "id": existing_id or uuid.uuid4().hex[:10],
        "category": category,
        "name": name,
        "quantity": quantity,
        "unit_cost": round(unit_cost, 2),
        "platform": specs["platform"],
        "ram_type": specs["ram_type"],
        "capacity_gb": specs["capacity_gb"],
        "speed_mhz": specs["speed_mhz"],
        "notes": notes,
        "added_at": body.get("added_at") or time.time(),
    }


def add_item(body, path=None):
    item = normalize_item(body)
    with _LOCK:
        items = load_inventory(path)
        items.insert(0, item)
        save_inventory(items, path)
    return item


def update_item(item_id, body, path=None):
    with _LOCK:
        items = load_inventory(path)
        for idx, cur in enumerate(items):
            if cur["id"] == item_id:
                merged = {**cur, **body}
                updated = normalize_item(merged, existing_id=item_id)
                items[idx] = updated
                save_inventory(items, path)
                return updated
    return None


def delete_item(item_id, path=None):
    with _LOCK:
        items = load_inventory(path)
        kept = [it for it in items if it["id"] != item_id]
        if len(kept) == len(items):
            return False
        save_inventory(kept, path)
    return True


def summarize_inventory(items):
    total_units = sum(it["quantity"] for it in items)
    total_cost = round(sum(it["quantity"] * it["unit_cost"] for it in items), 2)
    by_cat = {}
    ram_gb = {"DDR4": 0, "DDR5": 0, "DDR3": 0}
    ram_sticks = {"DDR4": 0, "DDR5": 0, "DDR3": 0}
    for it in items:
        by_cat[it["category"]] = by_cat.get(it["category"], 0) + it["quantity"]
        if it["category"] == "ram" and it.get("ram_type") in ram_gb:
            rt = it["ram_type"]
            ram_sticks[rt] += it["quantity"]
            if it.get("capacity_gb"):
                ram_gb[rt] += it["quantity"] * it["capacity_gb"]
    return {
        "distinct_items": len(items),
        "total_units": total_units,
        "total_cost": total_cost,
        "by_category": by_cat,
        "ram_gb": ram_gb,
        "ram_sticks": ram_sticks,
    }


def suggest_builds(items):
    """Generate actionable local-flip PC build plans anchored on the user's owned parts."""
    if not items:
        return []

    builds = []
    by_cat = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)

    ddr4_ram = [r for r in by_cat.get("ram", []) if r.get("ram_type") == "DDR4"]
    ddr5_ram = [r for r in by_cat.get("ram", []) if r.get("ram_type") == "DDR5"]
    cpus = by_cat.get("cpu", [])
    mobos = by_cat.get("mobo", [])
    gpus = by_cat.get("gpu", [])

    # 1. If the user owns a CPU or Motherboard, anchor a build around it first.
    if cpus or mobos:
        anchor = cpus[0] if cpus else mobos[0]
        anchor_specs = compat.detect_specs(anchor["name"], category=anchor["category"])
        plat = anchor.get("platform") or anchor_specs.get("platform") or ""
        plat_label = plat or "Unknown Platform"
        ram_gen = anchor.get("ram_type") or (
            anchor_specs.get("ddr") if anchor_specs.get("ddr") in ("DDR4", "DDR5") else ("DDR5" if plat == "AM5" else "DDR4")
        )
        owned_list = [f"{CATEGORY_LABELS[anchor['category']]}: {anchor['name']}"]
        owned_cost = float(anchor.get("unit_cost") or 0.0)
        missing = []
        est_spend = 0.0

        if anchor["category"] == "cpu":
            matching_mobo = next(
                (m for m in mobos if plat and (m.get("platform") or compat.detect_specs(m["name"], "mobo").get("platform")) == plat),
                None,
            )
            if matching_mobo:
                owned_list.append(f"Motherboard: {matching_mobo['name']}")
                owned_cost += float(matching_mobo.get("unit_cost") or 0.0)
            else:
                mb_cost = local_flip.PART_COMPLETION_COSTS.get(f"mobo_{plat}", 85.0)
                missing.append({"part": "Motherboard", "target": f"{plat_label} {ram_gen} board", "budget": mb_cost})
                est_spend += mb_cost
        else:
            matching_cpu = next(
                (c for c in cpus if plat and (c.get("platform") or compat.detect_specs(c["name"], "cpu").get("platform")) == plat),
                None,
            )
            if matching_cpu:
                owned_list.append(f"CPU: {matching_cpu['name']}")
                owned_cost += float(matching_cpu.get("unit_cost") or 0.0)
            else:
                cpu_cost = local_flip.PART_COMPLETION_COSTS.get(f"cpu_{plat}", 95.0)
                missing.append({"part": "CPU", "target": f"Compatible {plat_label} 6-core CPU", "budget": cpu_cost})
                est_spend += cpu_cost

        matching_ram = ddr5_ram if ram_gen == "DDR5" else ddr4_ram
        if matching_ram:
            r = matching_ram[0]
            used_sticks = min(2, r["quantity"])
            owned_list.append(f"RAM: {used_sticks}x {r['name']}")
            owned_cost += float(r.get("unit_cost") or 0.0) * used_sticks
        else:
            r_cost = local_flip.PART_COMPLETION_COSTS["ram_32_ddr5"] if ram_gen == "DDR5" else local_flip.PART_COMPLETION_COSTS["ram_16_ddr4"]
            missing.append({"part": "RAM", "target": f"{'32GB' if ram_gen == 'DDR5' else '16GB'} {ram_gen}", "budget": r_cost})
            est_spend += r_cost

        target_gpu = "RTX 3070" if plat in ("AM4", "LGA1700") else ("RTX 4070" if plat == "AM5" else "RTX 3060")
        if gpus:
            g = gpus[0]
            owned_list.append(f"GPU: {g['name']}")
            owned_cost += float(g.get("unit_cost") or 0.0)
            g_spec = compat.parse_gpu_specs(g["name"])
            if g_spec.get("gpu_model"):
                target_gpu = g_spec["gpu_model"]
        else:
            gpu_target, gpu_cost, _ = local_flip.TARGET_GPU_BY_PLATFORM_TIER.get(
                (plat, anchor_specs.get("cpu_tier") or "mid"), ("RTX 3060 TI", 215.0, 650)
            )
            target_gpu = gpu_target
            missing.append({"part": "GPU", "target": f"{gpu_target} (used)", "budget": gpu_cost})
            est_spend += gpu_cost

        if not by_cat.get("storage"):
            missing.append({"part": "Storage", "target": "1TB NVMe M.2 SSD", "budget": local_flip.PART_COMPLETION_COSTS["nvme"]})
            est_spend += local_flip.PART_COMPLETION_COSTS["nvme"]
        else:
            owned_list.append(f"Storage: {by_cat['storage'][0]['name']}")
            owned_cost += float(by_cat["storage"][0].get("unit_cost") or 0.0)

        if not by_cat.get("psu"):
            missing.append({"part": "PSU", "target": "650W 80+ Bronze/Gold PSU", "budget": local_flip.PART_COMPLETION_COSTS["psu_650"]})
            est_spend += local_flip.PART_COMPLETION_COSTS["psu_650"]
        else:
            owned_list.append(f"PSU: {by_cat['psu'][0]['name']}")
            owned_cost += float(by_cat["psu"][0].get("unit_cost") or 0.0)

        if not by_cat.get("case"):
            missing.append({"part": "Case", "target": "RGB tempered-glass mATX/ATX case", "budget": local_flip.PART_COMPLETION_COSTS["case"]})
            est_spend += local_flip.PART_COMPLETION_COSTS["case"]
        else:
            owned_list.append(f"Case: {by_cat['case'][0]['name']}")
            owned_cost += float(by_cat["case"][0].get("unit_cost") or 0.0)

        est_local_sale = round(
            local_flip.LOCAL_GPU_SALE_BASE.get(target_gpu, 620.0) + local_flip.PLATFORM_SALE_ADJ.get(plat, 0.0), 2
        )
        owned_cost = round(owned_cost, 2)
        est_spend = round(est_spend, 2)
        total_build_cost = round(owned_cost + est_spend, 2)
        est_net_profit = round(est_local_sale - total_build_cost, 2)

        builds.append({
            "title": f"{plat_label} Custom Build (Anchored on {anchor['name']})",
            "tier": "Owned Platform",
            "builds_possible": 1,
            "owned_used": owned_list,
            "missing_parts": missing,
            "owned_cost": owned_cost,
            "est_remaining_spend": est_spend,
            "total_build_cost": total_build_cost,
            "est_local_sale": est_local_sale,
            "est_net_profit": est_net_profit,
            "why": f"Uses your owned {anchor['name']} ({plat_label}/{ram_gen}) paired with {target_gpu} for an estimated ${est_local_sale:.0f} local sale.",
        })

    # 2. DDR4 RAM-anchored builds (handles 4x16GB -> 2x 32GB builds + 1x 64GB build!)
    if ddr4_ram:
        total_sticks = sum(r["quantity"] for r in ddr4_ram)
        stick_cap = ddr4_ram[0].get("capacity_gb") or 16
        speed = ddr4_ram[0].get("speed_mhz") or 3200
        total_gb = sum(r["quantity"] * (r.get("capacity_gb") or 16) for r in ddr4_ram)
        dual_kits = max(1, total_sticks // 2)
        kit_gb = stick_cap * min(2, total_sticks)

        builds.append({
            "title": f"AM4 1080p/1440p Gaming Flip ({kit_gb}GB DDR4-{speed})",
            "tier": f"Best ROI · Can build {dual_kits}x" if dual_kits > 1 else "Best ROI",
            "builds_possible": dual_kits,
            "owned_used": [f"RAM: {min(2, total_sticks)}x {stick_cap}GB DDR4-{speed} ({kit_gb}GB dual-channel)"],
            "missing_parts": [
                {"part": "CPU + Mobo Combo", "target": "Ryzen 5 5600 / 3600 + B450/B550 (No RAM)", "budget": 155},
                {"part": "GPU", "target": "RTX 3060 12GB or RX 6600 XT", "budget": 195},
                {"part": "Storage + PSU + Case", "target": "1TB NVMe + 600W PSU + RGB Case", "budget": 135},
            ],
            "est_remaining_spend": 485,
            "est_local_sale": 675,
            "why": (
                f"Splitting your {total_sticks} sticks ({total_gb}GB) into {dual_kits} dual-channel {kit_gb}GB kits "
                f"maximizes local flip margin, because gaming buyers rarely pay extra for 64GB over 32GB."
                if dual_kits > 1
                else f"Targets discounted RAM-less AM4 combos on eBay and pairs them with your {kit_gb}GB DDR4-{speed}."
            ),
        })

        builds.append({
            "title": f"LGA1700 DDR4 Gaming Flip ({kit_gb}GB DDR4-{speed})",
            "tier": "High Demand Local Flip",
            "builds_possible": dual_kits,
            "owned_used": [f"RAM: {min(2, total_sticks)}x {stick_cap}GB DDR4-{speed} ({kit_gb}GB dual-channel)"],
            "missing_parts": [
                {"part": "CPU + Mobo Combo", "target": "Core i5-12400F / 12600K + B660/Z690 DDR4 (No RAM)", "budget": 195},
                {"part": "GPU", "target": "RTX 3060 Ti / RTX 4060", "budget": 235},
                {"part": "Storage + PSU + Case", "target": "1TB NVMe + 650W PSU + Mesh Case", "budget": 140},
            ],
            "est_remaining_spend": 570,
            "est_local_sale": 775,
            "why": "12th-gen Intel DDR4 combos sell fast locally and let you reuse DDR4-3200 without paying DDR5 prices.",
        })

        if total_sticks >= 4 and total_gb >= 64:
            builds.append({
                "title": f"Creator / Workstation Rig (All {total_sticks} sticks · {total_gb}GB DDR4-{speed})",
                "tier": "Single High-Ticket Flip",
                "builds_possible": 1,
                "owned_used": [f"RAM: {total_sticks}x {stick_cap}GB DDR4-{speed} ({total_gb}GB quad-stick)"],
                "missing_parts": [
                    {"part": "CPU + 4-DIMM Mobo", "target": "Ryzen 7 5700X / Ryzen 9 5900X + 4-slot B550/X570 (No RAM)", "budget": 245},
                    {"part": "GPU", "target": "RTX 3070 8GB or RTX 3060 12GB (CUDA/VRAM)", "budget": 240},
                    {"part": "Storage + PSU + Case", "target": "1TB NVMe + 650W-750W PSU + Clean ATX Case", "budget": 150},
                ],
                "est_remaining_spend": 635,
                "est_local_sale": 880,
                "why": f"Uses all {total_gb}GB in one 4-DIMM ATX board for video editors, local AI hobbyists, or heavy multitaskers.",
            })

    # 3. DDR5 RAM-anchored build
    if ddr5_ram:
        total_sticks = sum(r["quantity"] for r in ddr5_ram)
        stick_cap = ddr5_ram[0].get("capacity_gb") or 16
        speed = ddr5_ram[0].get("speed_mhz") or 5600
        kit_gb = stick_cap * min(2, total_sticks)
        builds.append({
            "title": f"AM5 Modern Gaming Flip ({kit_gb}GB DDR5-{speed})",
            "tier": "Modern Platform",
            "builds_possible": max(1, total_sticks // 2),
            "owned_used": [f"RAM: {min(2, total_sticks)}x {stick_cap}GB DDR5-{speed}"],
            "missing_parts": [
                {"part": "CPU + Mobo Combo", "target": "Ryzen 5 7600 / 7500F + B650 board (No RAM)", "budget": 250},
                {"part": "GPU", "target": "RTX 4060 Ti / RX 7700 XT", "budget": 310},
                {"part": "Storage + PSU + Case", "target": "1TB NVMe + 650W PSU + Case", "budget": 145},
            ],
            "est_remaining_spend": 705,
            "est_local_sale": 950,
            "why": "AM5 builds command top local resale value and pair directly with your owned DDR5 sticks.",
        })

    # 4. GPU-anchored build when no CPU/Mobo/RAM triggered yet
    if gpus and not (cpus or mobos or ddr4_ram or ddr5_ram):
        g = gpus[0]
        builds.append({
            "title": f"Complete Gaming Flip around {g['name']}",
            "tier": "GPU Ready",
            "builds_possible": 1,
            "owned_used": [f"GPU: {g['name']}"],
            "missing_parts": [
                {"part": "CPU + Mobo + RAM", "target": "Ryzen 5 5600 + B550 + 16GB/32GB DDR4 combo", "budget": 210},
                {"part": "Storage + PSU + Case", "target": "1TB NVMe + 600W PSU + Case", "budget": 135},
            ],
            "est_remaining_spend": 345,
            "est_local_sale": 625,
            "why": f"Turns your sitting {g['name']} into a complete ready-to-play local PC flip.",
        })

    return builds


def suggest_purchases(items, scanned_listings, limit=12, triage_state=None):
    """
    Cross-reference owned inventory against live scanned eBay listings using compat.py
    and local_flip.py, ranking the best complementary purchases by local build profit unlocked.
    """
    if not items or not scanned_listings:
        return []

    import triage as _triage
    tri = triage_state if triage_state is not None else _triage.load_triage()

    owned_ram_types = {it["ram_type"] for it in items if it["category"] == "ram" and it.get("ram_type")}
    owned_cpus = [it for it in items if it["category"] == "cpu"]
    owned_mobos = [it for it in items if it["category"] == "mobo"]
    owned_gpus = [it for it in items if it["category"] == "gpu"]
    owned_platforms = set()
    for it in items:
        plat = it.get("platform") or compat.detect_specs(it["name"], it["category"]).get("platform")
        if plat:
            owned_platforms.add(plat)
    needs_gpu = not owned_gpus and bool(owned_ram_types or owned_platforms)
    needs_cpu = not owned_cpus and bool(owned_mobos)
    needs_mobo = not owned_mobos and bool(owned_cpus)

    matches = []
    for d in scanned_listings:
        if d.get("confidence") == "none":
            continue
        iid = d.get("item_id") or d.get("listing_url") or d.get("title")
        if _triage.is_hidden(iid, d.get("price", 0), tri):
            continue
        title = d.get("title") or ""
        parts = d.get("parts") or []
        part_kinds = {p["part"] for p in parts}
        flags_text = " ".join(d.get("flags") or []).lower()

        # Skip damaged/untested listings for purchase recommendations.
        if any(bad in flags_text for bad in ("damaged", "not working", "for parts", "untested", "as-is")):
            continue

        combined_text = " ".join([title] + [str(p.get("model") or "") for p in parts])
        l_specs = compat.detect_specs(combined_text)
        l_plat = l_specs.get("platform") or ""
        l_ddr = l_specs.get("ddr") or ""

        reasons = []
        fit_score = 0
        completes_build = False

        # Case A: User owns DDR4/DDR5 RAM -> prioritize compatible CPU+Mobo combos with NO RAM!
        if owned_ram_types and "cpu" in part_kinds and "mobo" in part_kinds and "ram" not in part_kinds:
            for ram_gen in owned_ram_types:
                if compat.ddr_compatible(ram_gen, l_ddr) is True:
                    reasons.append(f"Pairs with your owned {ram_gen} RAM (listing has no RAM)")
                    fit_score += 45
                    if "ram isn't included" in flags_text:
                        fit_score += 10
                    break

        # Case B: User owns a CPU or Mobo -> match exact compatible platform via compat.py
        if owned_platforms and l_plat and l_plat in owned_platforms:
            if needs_mobo and "mobo" in part_kinds and "cpu" not in part_kinds:
                reasons.append(f"Compatible {l_plat} motherboard for your owned CPU")
                fit_score += 50
                completes_build = True
            elif needs_cpu and "cpu" in part_kinds and "mobo" not in part_kinds:
                reasons.append(f"Compatible {l_plat} CPU for your owned motherboard")
                fit_score += 50
                completes_build = True
            elif "ram" in part_kinds and "cpu" not in part_kinds and "mobo" not in part_kinds:
                reasons.append(f"Compatible {l_ddr or l_plat} RAM for your {l_plat} build")
                fit_score += 30
            else:
                reasons.append(f"Matches your {l_plat} platform")
                fit_score += 25

        # Case C: User needs a GPU to complete a build
        if needs_gpu and "gpu" in part_kinds and l_specs.get("gpu_model"):
            reasons.append(f"Completes a full build with your owned parts ({l_specs['gpu_model']})")
            fit_score += 35
            completes_build = True

        # Case D: User owns a GPU -> needs a modern CPU+Mobo combo
        if owned_gpus and "cpu" in part_kinds and "mobo" in part_kinds and l_plat in ("AM4", "AM5", "LGA1700"):
            reasons.append(f"{l_plat} combo pairs with your owned {owned_gpus[0]['name']}")
            fit_score += 40
            completes_build = True

        if not reasons:
            continue

        profit = d.get("profit", 0)
        lf = d.get("local_flip") or local_flip.estimate_local_flip(d, parts, extras=d.get("extras"))
        local_profit = lf.get("local_profit", 0.0)

        # Keep listings that either beat strict part-out break-even OR yield strong local flip profit.
        if profit < -25 and local_profit < 80:
            continue

        rank_score = fit_score + max(profit, local_profit * 0.5)
        matches.append({
            "item_id": d.get("item_id", ""),
            "title": title,
            "listing_url": d.get("listing_url", ""),
            "image_url": d.get("image_url", ""),
            "search": d.get("search", ""),
            "price": d.get("price", 0),
            "shipping": d.get("shipping", 0),
            "tax": d.get("tax", 0),
            "parts_value": d.get("parts_value", 0),
            "profit": profit,
            "local_profit": local_profit,
            "est_local_sale": lf.get("est_local_sale", 0.0),
            "total_build_cost": lf.get("total_build_cost", 0.0),
            "max_buy_price": lf.get("max_buy_price", 0.0),
            "max_offer_price": lf.get("max_offer_price", 0.0),
            "completes_build": completes_build,
            "confidence": d.get("confidence", "low"),
            "post_date": d.get("post_date", ""),
            "reasons": reasons,
            "score": round(rank_score, 2),
        })

    matches.sort(key=lambda m: m["score"], reverse=True)
    return matches[:limit]


# ------------------------------------------------------------------
# Actual Build & Local Flip Ledger (data/builds.json)
# ------------------------------------------------------------------
BUILD_STATUSES = ("building", "listed", "sold")


def load_builds(path=BUILDS_FILE):
    with _LOCK:
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def save_builds(builds, path=BUILDS_FILE):
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(builds, f, indent=2)
        os.replace(tmp, path)


def normalize_build(body, existing_id=None):
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 200:
        raise ValueError("Enter a build name under 200 characters.")
    status = str(body.get("status") or "building").strip().lower()
    if status not in BUILD_STATUSES:
        raise ValueError("Status must be building, listed, or sold.")
    parts_summary = str(body.get("parts_summary") or "").strip()[:400]
    try:
        parts_cost = float(body.get("parts_cost") or 0.0)
        extra_cost = float(body.get("extra_cost") or 0.0)
        sale_price = float(body.get("sale_price") or 0.0)
    except (TypeError, ValueError):
        raise ValueError("Costs and sale price must be numbers of 0 or more.")
    if not all(math.isfinite(x) and x >= 0 for x in (parts_cost, extra_cost, sale_price)):
        raise ValueError("Costs and sale price must be finite numbers of 0 or more.")
    total_cost = round(parts_cost + extra_cost, 2)
    net_profit = round(sale_price - total_cost, 2) if status == "sold" and sale_price > 0 else None
    notes = str(body.get("notes") or "").strip()[:400]
    return {
        "id": existing_id or ("bld-" + uuid.uuid4().hex[:8]),
        "name": name,
        "status": status,
        "parts_summary": parts_summary,
        "parts_cost": round(parts_cost, 2),
        "extra_cost": round(extra_cost, 2),
        "total_cost": total_cost,
        "sale_price": round(sale_price, 2),
        "net_profit": net_profit,
        "notes": notes,
        "created_at": body.get("created_at") or time.time(),
        "sold_at": body.get("sold_at") or (time.time() if status == "sold" else None),
    }


def add_build(body, path=BUILDS_FILE):
    rec = normalize_build(body)
    with _LOCK:
        builds = load_builds(path)
        builds.insert(0, rec)
        save_builds(builds, path)
    return rec


def update_build(build_id, body, path=BUILDS_FILE):
    with _LOCK:
        builds = load_builds(path)
        for idx, cur in enumerate(builds):
            if cur["id"] == build_id:
                updated = normalize_build({**cur, **body}, existing_id=build_id)
                builds[idx] = updated
                save_builds(builds, path)
                return updated
    return None


def delete_build(build_id, path=BUILDS_FILE):
    with _LOCK:
        builds = load_builds(path)
        kept = [b for b in builds if b["id"] != build_id]
        if len(kept) == len(builds):
            return False
        save_builds(kept, path)
    return True


def summarize_builds(builds):
    sold = [b for b in builds if b.get("status") == "sold" and b.get("net_profit") is not None]
    realized_profit = round(sum(b["net_profit"] for b in sold), 2)
    total_invested = round(sum(b.get("total_cost", 0) for b in builds), 2)
    avg_profit = round(realized_profit / len(sold), 2) if sold else 0.0
    return {
        "total_builds": len(builds),
        "sold_count": len(sold),
        "realized_profit": realized_profit,
        "avg_profit": avg_profit,
        "total_invested": total_invested,
    }
