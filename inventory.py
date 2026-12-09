"""
Personal PC parts inventory, build suggester, and live eBay purchase matcher.

Stores owned parts in data/inventory.json and recommends:
  1. Concrete PC builds you can assemble from your current shelf (including
     splitting multi-stick RAM kits across multiple local-flip builds).
  2. Specific eBay scanner listings that pair directly with parts you already own
     (for example, DDR4 CPU+Mobo combos with no RAM when you own DDR4 sticks).
"""

import json
import os
import re
import threading
import time
import uuid

INVENTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "inventory.json")
BUILDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "builds.json")
_LOCK = threading.Lock()

CATEGORIES = ("ram", "cpu", "mobo", "gpu", "storage", "psu", "case", "cooler")
CATEGORY_LABELS = {
    "ram": "RAM",
    "cpu": "CPU",
    "mobo": "Motherboard",
    "gpu": "GPU",
    "storage": "Storage",
    "psu": "PSU",
    "case": "Case",
    "cooler": "Cooler",
}


def detect_specs(category, name, explicit_platform="", explicit_ram_type="", explicit_capacity_gb=None):
    """Infer platform/socket, DDR generation, per-stick capacity, and speed from a part name."""
    t = (name or "").upper()
    ram_type = (explicit_ram_type or "").upper()
    platform = (explicit_platform or "").upper()
    cap_gb = explicit_capacity_gb
    speed_mhz = None

    if not ram_type:
        if "DDR5" in t:
            ram_type = "DDR5"
        elif "DDR4" in t:
            ram_type = "DDR4"
        elif "DDR3" in t:
            ram_type = "DDR3"

    if category == "ram":
        if cap_gb is None:
            m_cap = re.search(r"(\d{1,3})\s*GB", t)
            if m_cap:
                cap_gb = int(m_cap.group(1))
        m_spd = re.search(r"\b(2133|2400|2666|2933|3000|3200|3600|4000|4800|5200|5600|6000|6400)\b", t)
        if m_spd:
            speed_mhz = int(m_spd.group(1))

    if not platform and category in ("cpu", "mobo"):
        if re.search(r"\b(?:AM5|B650|X670|X870|B850|A620|RYZEN\s*[579]\s*[789]\d{3})\b", t):
            platform = "AM5"
            ram_type = ram_type or "DDR5"
        elif re.search(r"\b(?:AM4|B450|B550|X470|X570|A320|A520|RYZEN\s*[3579]\s*[1-5]\d{3})\b", t):
            platform = "AM4"
            ram_type = ram_type or "DDR4"
        elif re.search(r"\b(?:LGA\s*1700|B660|B760|Z690|Z790|H610|H670|I[3579]-1[234]\d{3})\b", t):
            platform = "LGA1700"
            ram_type = ram_type or ("DDR5" if "DDR5" in t else "DDR4")
        elif re.search(r"\b(?:LGA\s*1200|B460|B560|Z490|Z590|H410|H510|I[3579]-1[01]\d{3})\b", t):
            platform = "LGA1200"
            ram_type = ram_type or "DDR4"
        elif re.search(r"\b(?:LGA\s*1151|H310|B360|B365|Z370|Z390|Z270|H110|I[3579]-[6789]\d{3})\b", t):
            platform = "LGA1151"
            ram_type = ram_type or "DDR4"

    return {
        "platform": platform,
        "ram_type": ram_type,
        "capacity_gb": cap_gb,
        "speed_mhz": speed_mhz,
    }


def _default_items():
    return []


def load_inventory(path=INVENTORY_FILE):
    with _LOCK:
        if not os.path.exists(path):
            return _default_items()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def save_inventory(items, path=INVENTORY_FILE):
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
    if unit_cost < 0 or unit_cost > 100000:
        raise ValueError("Unit cost must be 0 or more.")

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


def add_item(body, path=INVENTORY_FILE):
    item = normalize_item(body)
    items = load_inventory(path)
    items.insert(0, item)
    save_inventory(items, path)
    return item


def update_item(item_id, body, path=INVENTORY_FILE):
    items = load_inventory(path)
    for idx, cur in enumerate(items):
        if cur["id"] == item_id:
            merged = {**cur, **body}
            updated = normalize_item(merged, existing_id=item_id)
            items[idx] = updated
            save_inventory(items, path)
            return updated
    return None


def delete_item(item_id, path=INVENTORY_FILE):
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
        plat = anchor.get("platform") or "AM4"
        ram_gen = anchor.get("ram_type") or ("DDR5" if plat == "AM5" else "DDR4")
        owned_list = [f"{CATEGORY_LABELS[anchor['category']]}: {anchor['name']}"]
        missing = []
        est_spend = 0

        if anchor["category"] == "cpu":
            matching_mobo = next((m for m in mobos if not m.get("platform") or m.get("platform") == plat), None)
            if matching_mobo:
                owned_list.append(f"Motherboard: {matching_mobo['name']}")
            else:
                missing.append({"part": "Motherboard", "target": f"{plat} {ram_gen} board", "budget": 90})
                est_spend += 90
        else:
            matching_cpu = next((c for c in cpus if not c.get("platform") or c.get("platform") == plat), None)
            if matching_cpu:
                owned_list.append(f"CPU: {matching_cpu['name']}")
            else:
                missing.append({"part": "CPU", "target": f"Compatible {plat} 6-core CPU", "budget": 95})
                est_spend += 95

        matching_ram = ddr5_ram if ram_gen == "DDR5" else ddr4_ram
        if matching_ram:
            r = matching_ram[0]
            owned_list.append(f"RAM: {min(2, r['quantity'])}x {r['name']}")
        else:
            missing.append({"part": "RAM", "target": f"32GB (2x16GB) {ram_gen}", "budget": 65 if ram_gen == "DDR4" else 95})
            est_spend += 65 if ram_gen == "DDR4" else 95

        if gpus:
            owned_list.append(f"GPU: {gpus[0]['name']}")
        else:
            missing.append({"part": "GPU", "target": "RTX 3060 12GB / RX 6600 XT", "budget": 195})
            est_spend += 195

        if not by_cat.get("storage"):
            missing.append({"part": "Storage", "target": "1TB NVMe M.2 SSD", "budget": 50})
            est_spend += 50
        else:
            owned_list.append(f"Storage: {by_cat['storage'][0]['name']}")

        if not by_cat.get("psu"):
            missing.append({"part": "PSU", "target": "550W-650W 80+ Bronze PSU", "budget": 45})
            est_spend += 45
        else:
            owned_list.append(f"PSU: {by_cat['psu'][0]['name']}")

        if not by_cat.get("case"):
            missing.append({"part": "Case", "target": "Tempered glass mATX/ATX case", "budget": 50})
            est_spend += 50
        else:
            owned_list.append(f"Case: {by_cat['case'][0]['name']}")

        builds.append({
            "title": f"{plat} Custom Build (Anchored on {anchor['name']})",
            "tier": "Owned Platform",
            "builds_possible": 1,
            "owned_used": owned_list,
            "missing_parts": missing,
            "est_remaining_spend": est_spend,
            "est_local_sale": est_spend + 185,
            "why": f"Uses your owned {anchor['name']} and avoids buying duplicate {ram_gen} platform parts.",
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


def suggest_purchases(items, scanned_listings, limit=12):
    """
    Cross-reference owned inventory against live scanned eBay listings and return
    the best complementary purchases to make right now.
    """
    if not items or not scanned_listings:
        return []

    owned_ram_types = {it["ram_type"] for it in items if it["category"] == "ram" and it.get("ram_type")}
    owned_platforms = {it["platform"] for it in items if it.get("platform")}
    owned_cats = {it["category"] for it in items}
    needs_gpu = "gpu" not in owned_cats and bool(owned_ram_types or owned_platforms)

    matches = []
    for d in scanned_listings:
        if d.get("confidence") == "none":
            continue
        title = d.get("title") or ""
        t_up = title.upper()
        parts = d.get("parts") or []
        part_kinds = {p["part"] for p in parts}
        flags_text = " ".join(d.get("flags") or []).lower()

        # Skip damaged/untested listings for purchase recommendations.
        if any(bad in flags_text for bad in ("damaged", "not working", "for parts", "untested", "as-is")):
            continue

        reasons = []
        fit_score = 0

        # Case A: User owns DDR4/DDR5 RAM -> prioritize compatible CPU+Mobo combos with NO RAM!
        if owned_ram_types and "cpu" in part_kinds and "mobo" in part_kinds and "ram" not in part_kinds:
            is_ddr5 = "DDR5" in t_up or any(k in t_up for k in ("AM5", "B650", "X670", "X870", "B850"))
            listing_ram = "DDR5" if is_ddr5 else "DDR4"
            if listing_ram in owned_ram_types:
                reasons.append(f"Pairs with your owned {listing_ram} RAM (listing has no RAM)")
                fit_score += 40
                if "ram isn't included" in flags_text:
                    fit_score += 10

        # Case B: User owns a CPU or Mobo -> look for matching platform or GPU
        if owned_platforms:
            for plat in owned_platforms:
                if plat in t_up:
                    reasons.append(f"Matches your {plat} platform")
                    fit_score += 25

        # Case C: User needs a GPU to complete a build
        if needs_gpu and d.get("search") == "GPU" and "gpu" in part_kinds:
            reasons.append("Completes a full build with your owned parts (you need a GPU)")
            fit_score += 20

        if not reasons:
            continue

        profit = d.get("profit", 0)
        # Strict filter: only recommend listings that are near or above break-even on strict pricing.
        if profit < -25:
            continue

        matches.append({
            "title": title,
            "listing_url": d.get("listing_url", ""),
            "search": d.get("search", ""),
            "price": d.get("price", 0),
            "shipping": d.get("shipping", 0),
            "tax": d.get("tax", 0),
            "parts_value": d.get("parts_value", 0),
            "profit": profit,
            "confidence": d.get("confidence", "low"),
            "post_date": d.get("post_date", ""),
            "reasons": reasons,
            "score": fit_score + profit,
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
    if parts_cost < 0 or extra_cost < 0 or sale_price < 0:
        raise ValueError("Costs and sale price must be 0 or more.")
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
    builds = load_builds(path)
    builds.insert(0, rec)
    save_builds(builds, path)
    return rec


def update_build(build_id, body, path=BUILDS_FILE):
    builds = load_builds(path)
    for idx, cur in enumerate(builds):
        if cur["id"] == build_id:
            updated = normalize_build({**cur, **body}, existing_id=build_id)
            builds[idx] = updated
            save_builds(builds, path)
            return updated
    return None


def delete_build(build_id, path=BUILDS_FILE):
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
