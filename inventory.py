"""
Personal PC parts inventory, build suggester, live eBay purchase matcher,
and connected build/local-flip ledger.

Stores owned parts in data/inventory.json and builds in data/builds.json:
  1. Tracks part lifecycle (available -> in_build -> sold) with accurate RAM kit splitting.
  2. Recommends hardware-compatible PC builds anchored on available shelf parts with
     real owned_cost, total_build_cost, and net profit.
  3. Matches live eBay listings against available shelf parts using compat.py and
     shelf-aware local flip economics.
  4. Allocates shelf parts into builds and tracks realized local sales (which also
     calibrate local_flip.py sale baselines).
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
ITEM_STATUSES = ("available", "in_build", "sold")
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
            if parsed.get("stick_gb"):
                cap_gb = parsed["stick_gb"]
            else:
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
        "sticks": parsed.get("sticks") or 0,
        "stick_gb": parsed.get("stick_gb") or 0,
    }


def available_items(items):
    """Return only shelf items available for new builds (excludes in_build and sold)."""
    return [it for it in (items or []) if (it.get("status") or "available") == "available"]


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

    explicit_platform = str(body.get("platform") or "").strip()
    explicit_ram_type = str(body.get("ram_type") or "").strip()
    specs = detect_specs(
        category,
        name,
        explicit_platform=explicit_platform,
        explicit_ram_type=explicit_ram_type,
        explicit_capacity_gb=cap_gb,
    )

    # Normalize multi-stick RAM kit names like "32GB (2x16GB) DDR4" entered as qty=1
    # so quantity means sticks and capacity_gb means per-stick capacity.
    if (
        category == "ram"
        and existing_id is None
        and quantity == 1
        and cap_raw in (None, "")
        and specs.get("sticks", 0) > 1
        and specs.get("stick_gb", 0) > 0
    ):
        sticks = specs["sticks"]
        quantity = sticks
        unit_cost = round(unit_cost / sticks, 2)
        specs["capacity_gb"] = specs["stick_gb"]

    status = str(body.get("status") or "available").strip().lower()
    if status not in ITEM_STATUSES:
        status = "available"
    platform_source = body.get("platform_source")
    if platform_source not in ("auto", "manual"):
        platform_source = "manual" if explicit_platform else "auto"

    notes = str(body.get("notes") or "").strip()[:400]
    return {
        "id": existing_id or uuid.uuid4().hex[:10],
        "category": category,
        "name": name,
        "quantity": quantity,
        "unit_cost": round(unit_cost, 2),
        # A $0 cost is ambiguous: free, or never entered. Only an explicit flag marks it free.
        "cost_known": unit_cost > 0 or bool(body.get("cost_known")),
        "platform": specs["platform"],
        "platform_source": platform_source,
        "ram_type": specs["ram_type"],
        "capacity_gb": specs["capacity_gb"],
        "speed_mhz": specs["speed_mhz"],
        "status": status,
        "build_id": body.get("build_id") or None,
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
                merged = dict(cur)
                name_changed = (
                    "name" in body
                    and str(body.get("name") or "").strip() != str(cur.get("name") or "").strip()
                )
                cat_changed = (
                    "category" in body
                    and str(body.get("category") or "").strip().lower() != str(cur.get("category") or "").strip().lower()
                )
                # When the part name/category changes, drop stale auto-detected specs
                # unless the user explicitly provided a new platform/ram_type override.
                if name_changed or cat_changed:
                    passed_plat = str(body.get("platform") or "").strip().upper()
                    old_plat = str(cur.get("platform") or "").strip().upper()
                    if not passed_plat or (passed_plat == old_plat and cur.get("platform_source", "auto") != "manual"):
                        merged["platform"] = ""
                        merged["platform_source"] = "auto"
                    if "ram_type" not in body or not body.get("ram_type"):
                        merged["ram_type"] = ""
                    if "capacity_gb" not in body or body.get("capacity_gb") in (None, ""):
                        merged["capacity_gb"] = None
                for k, v in body.items():
                    if k == "platform" and name_changed and str(v or "").strip().upper() == str(cur.get("platform") or "").strip().upper() and cur.get("platform_source", "auto") != "manual":
                        continue
                    merged[k] = v
                if "platform" in body and str(body.get("platform") or "").strip() and str(body.get("platform") or "").strip().upper() != str(cur.get("platform") or "").strip().upper():
                    merged["platform_source"] = "manual"
                elif "platform" in body and not str(body.get("platform") or "").strip():
                    merged["platform_source"] = "auto"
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
    avail = available_items(items)
    in_build = [it for it in (items or []) if it.get("status") == "in_build"]
    total_units = sum(it["quantity"] for it in avail)
    total_cost = round(sum(it["quantity"] * it["unit_cost"] for it in avail), 2)
    allocated_units = sum(it["quantity"] for it in in_build)
    allocated_cost = round(sum(it["quantity"] * it["unit_cost"] for it in in_build), 2)
    by_cat = {}
    ram_gb = {"DDR4": 0, "DDR5": 0, "DDR3": 0}
    ram_sticks = {"DDR4": 0, "DDR5": 0, "DDR3": 0}
    for it in avail:
        by_cat[it["category"]] = by_cat.get(it["category"], 0) + it["quantity"]
        if it["category"] == "ram" and it.get("ram_type") in ram_gb:
            rt = it["ram_type"]
            ram_sticks[rt] += it["quantity"]
            if it.get("capacity_gb"):
                ram_gb[rt] += it["quantity"] * it["capacity_gb"]
    return {
        "distinct_items": len(avail),
        "total_units": total_units,
        "total_cost": total_cost,
        "allocated_units": allocated_units,
        "allocated_cost": allocated_cost,
        "by_category": by_cat,
        "ram_gb": ram_gb,
        "ram_sticks": ram_sticks,
    }


def _select_compatible_psu(psus, min_psu_w):
    """Return an owned PSU meeting min_psu_w (or with unspecified wattage), else None."""
    for p in psus or []:
        watt = compat.parse_psu_wattage(p.get("name") or "")
        if watt is None or watt >= min_psu_w:
            return p
    return None


def _attach_support_parts(by_cat, min_psu_w, owned_list, owned_ids, owned_cost, missing, est_spend):
    """Attach available storage, PSU (meeting GPU wattage), case, and cooler, or budget missing ones."""
    if by_cat.get("storage"):
        st = by_cat["storage"][0]
        owned_list.append(f"Storage: {st['name']}")
        owned_ids.append({"id": st["id"], "qty": 1})
        owned_cost += float(st.get("unit_cost") or 0.0)
    else:
        c = local_flip.PART_COMPLETION_COSTS["nvme"]
        missing.append({"part": "Storage", "target": "1TB NVMe M.2 SSD", "budget": c})
        est_spend += c

    psu = _select_compatible_psu(by_cat.get("psu"), min_psu_w)
    if psu:
        owned_list.append(f"PSU: {psu['name']}")
        owned_ids.append({"id": psu["id"], "qty": 1})
        owned_cost += float(psu.get("unit_cost") or 0.0)
    else:
        p_cost, p_label = local_flip._psu_cost_for_wattage(min_psu_w)
        missing.append({"part": "PSU", "target": p_label, "budget": p_cost})
        est_spend += p_cost

    if by_cat.get("case"):
        cs = by_cat["case"][0]
        owned_list.append(f"Case: {cs['name']}")
        owned_ids.append({"id": cs["id"], "qty": 1})
        owned_cost += float(cs.get("unit_cost") or 0.0)
    else:
        c = local_flip.PART_COMPLETION_COSTS["case"]
        missing.append({"part": "Case", "target": "RGB tempered-glass mATX/ATX case", "budget": c})
        est_spend += c

    if by_cat.get("cooler"):
        cl = by_cat["cooler"][0]
        owned_list.append(f"Cooler: {cl['name']}")
        owned_ids.append({"id": cl["id"], "qty": 1})
        owned_cost += float(cl.get("unit_cost") or 0.0)
    else:
        c = local_flip.PART_COMPLETION_COSTS["cooler"]
        missing.append({"part": "Cooler", "target": "Tower Air Cooler", "budget": c})
        est_spend += c

    return owned_cost, est_spend


def suggest_builds(items):
    """Generate actionable, hardware-compatible local-flip PC build plans from available shelf parts."""
    avail = available_items(items)
    if not avail:
        return []

    builds = []
    by_cat = {}
    for it in avail:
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
        owned_list = [f"{CATEGORY_LABELS[anchor['category']]}: {anchor['name']}"]
        owned_ids = [{"id": anchor["id"], "qty": 1}]
        owned_cost = float(anchor.get("unit_cost") or 0.0)
        missing = []
        est_spend = 0.0
        compat_warnings = []
        selected_mobo = None

        if anchor["category"] == "cpu":
            selected_mobo = next(
                (m for m in mobos if plat and (m.get("platform") or compat.detect_specs(m["name"], "mobo").get("platform")) == plat),
                None,
            )
            if selected_mobo:
                owned_list.append(f"Motherboard: {selected_mobo['name']}")
                owned_ids.append({"id": selected_mobo["id"], "qty": 1})
                owned_cost += float(selected_mobo.get("unit_cost") or 0.0)
            else:
                mb_cost = local_flip.PART_COMPLETION_COSTS.get(f"mobo_{plat}", 85.0)
                missing.append({"part": "Motherboard", "target": f"{plat_label} board", "budget": mb_cost})
                est_spend += mb_cost
        else:
            selected_mobo = anchor
            matching_cpu = next(
                (c for c in cpus if plat and (c.get("platform") or compat.detect_specs(c["name"], "cpu").get("platform")) == plat),
                None,
            )
            if matching_cpu:
                owned_list.append(f"CPU: {matching_cpu['name']}")
                owned_ids.append({"id": matching_cpu["id"], "qty": 1})
                owned_cost += float(matching_cpu.get("unit_cost") or 0.0)
            else:
                cpu_cost = local_flip.PART_COMPLETION_COSTS.get(f"cpu_{plat}", 95.0)
                missing.append({"part": "CPU", "target": f"Compatible {plat_label} 6-core CPU", "budget": cpu_cost})
                est_spend += cpu_cost

        # Resolve RAM generation authoritatively from the selected motherboard first!
        board_ddr = ""
        if selected_mobo is not None:
            mb_parsed = compat.parse_mobo_specs(selected_mobo["name"])
            board_ddr = selected_mobo.get("ram_type") or mb_parsed.get("ddr") or ""
        ram_gen = ""
        if board_ddr in ("DDR4", "DDR5"):
            ram_gen = board_ddr
        elif board_ddr == "DDR4/DDR5":
            ram_gen = "DDR4/DDR5"
            compat_warnings.append(f"Verify whether {selected_mobo['name']} is a DDR4 or DDR5 board before pairing RAM.")
        elif anchor.get("ram_type") in ("DDR4", "DDR5"):
            ram_gen = anchor["ram_type"]
        elif anchor_specs.get("ddr") in ("DDR4", "DDR5"):
            ram_gen = anchor_specs["ddr"]
        elif plat in ("AM5", "LGA1851"):
            ram_gen = "DDR5"
        elif plat in ("AM4", "LGA1200", "LGA1151-v2"):
            ram_gen = "DDR4"
        else:
            ram_gen = "DDR4/DDR5"

        # Only attach owned RAM that is strictly compatible with ram_gen.
        if ram_gen == "DDR5" and ddr5_ram:
            r = ddr5_ram[0]
            used_sticks = min(2, r["quantity"])
            owned_list.append(f"RAM: {used_sticks}x {r['name']}")
            owned_ids.append({"id": r["id"], "qty": used_sticks})
            owned_cost += float(r.get("unit_cost") or 0.0) * used_sticks
        elif ram_gen == "DDR4" and ddr4_ram:
            r = ddr4_ram[0]
            used_sticks = min(2, r["quantity"])
            owned_list.append(f"RAM: {used_sticks}x {r['name']}")
            owned_ids.append({"id": r["id"], "qty": used_sticks})
            owned_cost += float(r.get("unit_cost") or 0.0) * used_sticks
        else:
            if ram_gen == "DDR5":
                r_cost = local_flip.PART_COMPLETION_COSTS["ram_32_ddr5"]
                missing.append({"part": "RAM", "target": "32GB DDR5 kit", "budget": r_cost})
                if ddr4_ram and selected_mobo:
                    compat_warnings.append(f"Owned DDR4 RAM is incompatible with DDR5 board ({selected_mobo['name']}).")
            elif ram_gen == "DDR4":
                r_cost = local_flip.PART_COMPLETION_COSTS["ram_16_ddr4"]
                missing.append({"part": "RAM", "target": "16GB DDR4 kit", "budget": r_cost})
                if ddr5_ram and selected_mobo:
                    compat_warnings.append(f"Owned DDR5 RAM is incompatible with DDR4 board ({selected_mobo['name']}).")
            else:
                r_cost = local_flip.PART_COMPLETION_COSTS["ram_16_ddr4"]
                missing.append({"part": "RAM", "target": "Verify DDR4 vs DDR5 kit for board", "budget": r_cost})
            est_spend += r_cost

        target_gpu = "RTX 3070" if plat in ("AM4", "LGA1700") else ("RTX 4070" if plat == "AM5" else "RTX 3060")
        min_psu_w = 600
        if gpus:
            g = gpus[0]
            owned_list.append(f"GPU: {g['name']}")
            owned_ids.append({"id": g["id"], "qty": 1})
            owned_cost += float(g.get("unit_cost") or 0.0)
            g_spec = compat.parse_gpu_specs(g["name"])
            if g_spec.get("gpu_model"):
                target_gpu = g_spec["gpu_model"]
            min_psu_w = g_spec.get("min_psu_w") or min_psu_w
        else:
            gpu_target, gpu_cost, req_psu = local_flip.TARGET_GPU_BY_PLATFORM_TIER.get(
                (plat, anchor_specs.get("cpu_tier") or "mid"), ("RTX 3060 TI", 215.0, 650)
            )
            target_gpu = gpu_target
            min_psu_w = max(min_psu_w, req_psu)
            missing.append({"part": "GPU", "target": f"{gpu_target} (used)", "budget": gpu_cost})
            est_spend += gpu_cost

        owned_cost, est_spend = _attach_support_parts(
            by_cat, min_psu_w, owned_list, owned_ids, owned_cost, missing, est_spend
        )

        base_sale, sale_source, _ = local_flip.get_calibrated_sale_base(target_gpu)
        est_local_sale = round(base_sale + local_flip.PLATFORM_SALE_ADJ.get(plat, 0.0), 2)
        owned_cost = round(owned_cost, 2)
        est_spend = round(est_spend, 2)
        total_build_cost = round(owned_cost + est_spend, 2)
        est_net_profit = round(est_local_sale - total_build_cost, 2)

        builds.append({
            "title": f"{plat_label} Custom Build (Anchored on {anchor['name']})",
            "tier": "Owned Platform",
            "builds_possible": 1,
            "platform": plat,
            "gpu_model": target_gpu,
            "owned_used": owned_list,
            "owned_item_ids": owned_ids,
            "missing_parts": missing,
            "compat_warnings": compat_warnings,
            "owned_cost": owned_cost,
            "est_remaining_spend": est_spend,
            "total_build_cost": total_build_cost,
            "est_local_sale": est_local_sale,
            "est_net_profit": est_net_profit,
            "sale_source": sale_source,
            "why": f"Uses your owned {anchor['name']} ({plat_label}/{ram_gen}) paired with {target_gpu} for an estimated ${est_local_sale:.0f} local sale.",
        })

    # 2. DDR4 RAM-anchored builds (handles 4x16GB -> 2x 32GB builds + 1x 64GB build!)
    if ddr4_ram:
        total_sticks = sum(r["quantity"] for r in ddr4_ram)
        first_r = ddr4_ram[0]
        stick_cap = first_r.get("capacity_gb") or 16
        speed = first_r.get("speed_mhz") or 3200
        total_gb = sum(r["quantity"] * (r.get("capacity_gb") or 16) for r in ddr4_ram)
        dual_kits = max(1, total_sticks // 2)
        kit_sticks = min(2, total_sticks)
        kit_gb = stick_cap * kit_sticks

        # Compute actual owned RAM cost for dual-channel kit and full quad-stick kit.
        dual_ids = []
        dual_cost = 0.0
        rem = kit_sticks
        for r in ddr4_ram:
            take = min(rem, r["quantity"])
            if take > 0:
                dual_ids.append({"id": r["id"], "qty": take})
                dual_cost += take * float(r.get("unit_cost") or 0.0)
                rem -= take
            if rem <= 0:
                break
        dual_cost = round(dual_cost, 2)

        am4_missing = [
            {"part": "CPU + Mobo Combo", "target": "Ryzen 5 5600 / 3600 + B450/B550 (No RAM)", "budget": 155.0},
            {"part": "GPU", "target": "RTX 3060 12GB or RX 6600 XT", "budget": 195.0},
            {"part": "Storage + PSU + Case + Cooler", "target": "1TB NVMe + 600W PSU + RGB Case + Cooler", "budget": 185.0},
        ]
        am4_spend = round(sum(m["budget"] for m in am4_missing), 2)
        am4_sale_base, am4_src, _ = local_flip.get_calibrated_sale_base("RTX 3060")
        am4_sale = round(am4_sale_base + (35.0 if kit_gb >= 32 else 0.0), 2)
        am4_total = round(dual_cost + am4_spend, 2)
        builds.append({
            "title": f"AM4 1080p/1440p Gaming Flip ({kit_gb}GB DDR4-{speed})",
            "tier": f"Best ROI · Can build {dual_kits}x" if dual_kits > 1 else "Best ROI",
            "builds_possible": dual_kits,
            "platform": "AM4",
            "gpu_model": "RTX 3060",
            "owned_used": [f"RAM: {kit_sticks}x {stick_cap}GB DDR4-{speed} ({kit_gb}GB dual-channel)"],
            "owned_item_ids": dual_ids,
            "missing_parts": am4_missing,
            "compat_warnings": [],
            "owned_cost": dual_cost,
            "est_remaining_spend": am4_spend,
            "total_build_cost": am4_total,
            "est_local_sale": am4_sale,
            "est_net_profit": round(am4_sale - am4_total, 2),
            "sale_source": am4_src,
            "why": (
                f"Splitting your {total_sticks} sticks ({total_gb}GB) into {dual_kits} dual-channel {kit_gb}GB kits "
                f"maximizes local flip margin, because gaming buyers rarely pay extra for 64GB over 32GB."
                if dual_kits > 1
                else f"Targets discounted RAM-less AM4 combos on eBay and pairs them with your {kit_gb}GB DDR4-{speed}."
            ),
        })

        lga_missing = [
            {"part": "CPU + Mobo Combo", "target": "Core i5-12400F / 12600K + B660/Z690 DDR4 (No RAM)", "budget": 195.0},
            {"part": "GPU", "target": "RTX 3060 Ti / RTX 4060", "budget": 235.0},
            {"part": "Storage + PSU + Case + Cooler", "target": "1TB NVMe + 650W PSU + Mesh Case + Cooler", "budget": 195.0},
        ]
        lga_spend = round(sum(m["budget"] for m in lga_missing), 2)
        lga_sale_base, lga_src, _ = local_flip.get_calibrated_sale_base("RTX 3060 TI")
        lga_sale = round(lga_sale_base + local_flip.PLATFORM_SALE_ADJ["LGA1700"] + (35.0 if kit_gb >= 32 else 0.0), 2)
        lga_total = round(dual_cost + lga_spend, 2)
        builds.append({
            "title": f"LGA1700 DDR4 Gaming Flip ({kit_gb}GB DDR4-{speed})",
            "tier": "High Demand Local Flip",
            "builds_possible": dual_kits,
            "platform": "LGA1700",
            "gpu_model": "RTX 3060 TI",
            "owned_used": [f"RAM: {kit_sticks}x {stick_cap}GB DDR4-{speed} ({kit_gb}GB dual-channel)"],
            "owned_item_ids": dual_ids,
            "missing_parts": lga_missing,
            "compat_warnings": [],
            "owned_cost": dual_cost,
            "est_remaining_spend": lga_spend,
            "total_build_cost": lga_total,
            "est_local_sale": lga_sale,
            "est_net_profit": round(lga_sale - lga_total, 2),
            "sale_source": lga_src,
            "why": "12th-gen Intel DDR4 combos sell fast locally and let you reuse DDR4-3200 without paying DDR5 prices.",
        })

        if total_sticks >= 4 and total_gb >= 64:
            all_ids = [{"id": r["id"], "qty": r["quantity"]} for r in ddr4_ram]
            all_cost = round(sum(r["quantity"] * float(r.get("unit_cost") or 0.0) for r in ddr4_ram), 2)
            ws_missing = [
                {"part": "CPU + 4-DIMM Mobo", "target": "Ryzen 7 5700X / Ryzen 9 5900X + 4-slot B550/X570 (No RAM)", "budget": 245.0},
                {"part": "GPU", "target": "RTX 3070 8GB or RTX 3060 12GB (CUDA/VRAM)", "budget": 245.0},
                {"part": "Storage + PSU + Case + Cooler", "target": "1TB NVMe + 650W-750W PSU + Clean ATX Case + Cooler", "budget": 200.0},
            ]
            ws_spend = round(sum(m["budget"] for m in ws_missing), 2)
            ws_sale_base, ws_src, _ = local_flip.get_calibrated_sale_base("RTX 3070")
            ws_sale = round(ws_sale_base + 55.0, 2)
            ws_total = round(all_cost + ws_spend, 2)
            builds.append({
                "title": f"Creator / Workstation Rig (All {total_sticks} sticks · {total_gb}GB DDR4-{speed})",
                "tier": "Single High-Ticket Flip",
                "builds_possible": 1,
                "platform": "AM4",
                "gpu_model": "RTX 3070",
                "owned_used": [f"RAM: {total_sticks}x {stick_cap}GB DDR4-{speed} ({total_gb}GB quad-stick)"],
                "owned_item_ids": all_ids,
                "missing_parts": ws_missing,
                "compat_warnings": [],
                "owned_cost": all_cost,
                "est_remaining_spend": ws_spend,
                "total_build_cost": ws_total,
                "est_local_sale": ws_sale,
                "est_net_profit": round(ws_sale - ws_total, 2),
                "sale_source": ws_src,
                "why": f"Uses all {total_gb}GB in one 4-DIMM ATX board for video editors, local AI hobbyists, or heavy multitaskers.",
            })

    # 3. DDR5 RAM-anchored build
    if ddr5_ram:
        total_sticks = sum(r["quantity"] for r in ddr5_ram)
        stick_cap = ddr5_ram[0].get("capacity_gb") or 16
        speed = ddr5_ram[0].get("speed_mhz") or 5600
        kit_sticks = min(2, total_sticks)
        kit_gb = stick_cap * kit_sticks
        d5_ids = []
        d5_cost = 0.0
        rem = kit_sticks
        for r in ddr5_ram:
            take = min(rem, r["quantity"])
            if take > 0:
                d5_ids.append({"id": r["id"], "qty": take})
                d5_cost += take * float(r.get("unit_cost") or 0.0)
                rem -= take
            if rem <= 0:
                break
        d5_cost = round(d5_cost, 2)
        d5_missing = [
            {"part": "CPU + Mobo Combo", "target": "Ryzen 5 7600 / 7500F + B650 board (No RAM)", "budget": 265.0},
            {"part": "GPU", "target": "RTX 4060 Ti / RX 7700 XT", "budget": 310.0},
            {"part": "Storage + PSU + Case + Cooler", "target": "1TB NVMe + 650W PSU + Case + Cooler", "budget": 195.0},
        ]
        d5_spend = round(sum(m["budget"] for m in d5_missing), 2)
        d5_sale_base, d5_src, _ = local_flip.get_calibrated_sale_base("RTX 4060 TI")
        d5_sale = round(d5_sale_base + local_flip.PLATFORM_SALE_ADJ["AM5"], 2)
        d5_total = round(d5_cost + d5_spend, 2)
        builds.append({
            "title": f"AM5 Modern Gaming Flip ({kit_gb}GB DDR5-{speed})",
            "tier": "Modern Platform",
            "builds_possible": max(1, total_sticks // 2),
            "platform": "AM5",
            "gpu_model": "RTX 4060 TI",
            "owned_used": [f"RAM: {kit_sticks}x {stick_cap}GB DDR5-{speed}"],
            "owned_item_ids": d5_ids,
            "missing_parts": d5_missing,
            "compat_warnings": [],
            "owned_cost": d5_cost,
            "est_remaining_spend": d5_spend,
            "total_build_cost": d5_total,
            "est_local_sale": d5_sale,
            "est_net_profit": round(d5_sale - d5_total, 2),
            "sale_source": d5_src,
            "why": "AM5 builds command top local resale value and pair directly with your owned DDR5 sticks.",
        })

    # 4. GPU-anchored build when no CPU/Mobo/RAM triggered yet
    if gpus and not (cpus or mobos or ddr4_ram or ddr5_ram):
        g = gpus[0]
        g_spec = compat.parse_gpu_specs(g["name"])
        target_gpu = g_spec.get("gpu_model") or "RTX 3060"
        gpu_tier = g_spec.get("gpu_tier") or "mid"
        min_psu_w = g_spec.get("min_psu_w") or 600
        plat, _, bundle_cost, bundle_label = local_flip.PLATFORM_BUNDLE_FOR_GPU_TIER.get(
            gpu_tier, local_flip.PLATFORM_BUNDLE_FOR_GPU_TIER["mid"]
        )
        owned_list = [f"GPU: {g['name']}"]
        owned_ids = [{"id": g["id"], "qty": 1}]
        owned_cost = float(g.get("unit_cost") or 0.0)
        missing = [{"part": "CPU + Mobo + RAM", "target": bundle_label, "budget": bundle_cost}]
        est_spend = bundle_cost
        owned_cost, est_spend = _attach_support_parts(
            by_cat, min_psu_w, owned_list, owned_ids, owned_cost, missing, est_spend
        )
        g_sale_base, g_src, _ = local_flip.get_calibrated_sale_base(target_gpu)
        g_sale = round(g_sale_base + local_flip.PLATFORM_SALE_ADJ.get(plat, 0.0), 2)
        owned_cost = round(owned_cost, 2)
        est_spend = round(est_spend, 2)
        g_total = round(owned_cost + est_spend, 2)
        builds.append({
            "title": f"Complete Gaming Flip around {g['name']}",
            "tier": "GPU Ready",
            "builds_possible": 1,
            "platform": plat,
            "gpu_model": target_gpu,
            "owned_used": owned_list,
            "owned_item_ids": owned_ids,
            "missing_parts": missing,
            "compat_warnings": [],
            "owned_cost": owned_cost,
            "est_remaining_spend": est_spend,
            "total_build_cost": g_total,
            "est_local_sale": g_sale,
            "est_net_profit": round(g_sale - g_total, 2),
            "sale_source": g_src,
            "why": f"Turns your sitting {g['name']} into a complete ready-to-play local PC flip.",
        })

    return builds


def _shelf_adjusted_economics(listing, lf, avail_by_cat, target_platform, target_ddr):
    """
    Compute build completion cost and profit after substituting compatible parts
    already owned on the user's shelf.
    """
    listing_parts = {p.get("part") for p in (listing.get("parts") or []) if p.get("model")}
    listing_landed = round(
        float(listing.get("price") or 0.0)
        + float(listing.get("shipping") or 0.0)
        + float(listing.get("tax") or 0.0),
        2,
    )
    owned_used_cost = 0.0
    extra_cash_needed = 0.0
    covered = set(listing_parts)
    missing_list = lf.get("missing_for_build") or []

    for m in missing_list:
        part = m.get("part")
        est_c = float(m.get("est_cost") or 0.0)
        if part == "cpu":
            match = next(
                (c for c in avail_by_cat.get("cpu", [])
                 if not target_platform or (c.get("platform") or compat.detect_specs(c["name"], "cpu").get("platform")) == target_platform),
                None,
            )
            if match:
                owned_used_cost += float(match.get("unit_cost") or 0.0)
                covered.add("cpu")
                continue
        elif part == "mobo":
            match = next(
                (mb for mb in avail_by_cat.get("mobo", [])
                 if not target_platform or (mb.get("platform") or compat.detect_specs(mb["name"], "mobo").get("platform")) == target_platform),
                None,
            )
            if match:
                owned_used_cost += float(match.get("unit_cost") or 0.0)
                covered.add("mobo")
                continue
        elif part == "ram":
            match = next(
                (r for r in avail_by_cat.get("ram", [])
                 if compat.ddr_compatible(r.get("ram_type") or "", target_ddr or "") is True),
                None,
            )
            if match:
                sticks = min(2, match["quantity"])
                owned_used_cost += float(match.get("unit_cost") or 0.0) * sticks
                covered.add("ram")
                continue
        elif part == "gpu" and avail_by_cat.get("gpu"):
            g = avail_by_cat["gpu"][0]
            owned_used_cost += float(g.get("unit_cost") or 0.0)
            covered.add("gpu")
            continue
        elif part == "platform_bundle":
            # Substitute individual owned CPU / Mobo / RAM against a standalone GPU listing.
            bundle_rem = est_c
            c_match = avail_by_cat.get("cpu", [None])[0]
            m_match = avail_by_cat.get("mobo", [None])[0]
            r_match = avail_by_cat.get("ram", [None])[0]
            if c_match:
                owned_used_cost += float(c_match.get("unit_cost") or 0.0)
                bundle_rem -= local_flip.PART_COMPLETION_COSTS.get(f"cpu_{target_platform}", 88.0)
                covered.add("cpu")
            if m_match:
                owned_used_cost += float(m_match.get("unit_cost") or 0.0)
                bundle_rem -= local_flip.PART_COMPLETION_COSTS.get(f"mobo_{target_platform}", 74.0)
                covered.add("mobo")
            if r_match:
                sticks = min(2, r_match["quantity"])
                owned_used_cost += float(r_match.get("unit_cost") or 0.0) * sticks
                bundle_rem -= local_flip.PART_COMPLETION_COSTS["ram_16_ddr4"]
                covered.add("ram")
            extra_cash_needed += max(0.0, bundle_rem)
            continue
        elif part in ("storage", "case", "cooler") and avail_by_cat.get(part):
            it = avail_by_cat[part][0]
            owned_used_cost += float(it.get("unit_cost") or 0.0)
            covered.add(part)
            continue
        elif part == "psu" and avail_by_cat.get("psu"):
            it = avail_by_cat["psu"][0]
            owned_used_cost += float(it.get("unit_cost") or 0.0)
            covered.add("psu")
            continue
        extra_cash_needed += est_c

    est_sale = float(lf.get("est_local_sale") or 0.0)
    cash_to_finish = round(listing_landed + extra_cash_needed, 2)
    shelf_total_cost = round(cash_to_finish + owned_used_cost, 2)
    shelf_profit = round(est_sale - shelf_total_cost, 2) if est_sale > 0 else 0.0
    all_core_covered = {"cpu", "mobo", "ram", "gpu"}.issubset(covered)
    return {
        "owned_cost_used": round(owned_used_cost, 2),
        "cash_to_finish": cash_to_finish,
        "shelf_total_cost": shelf_total_cost,
        "shelf_local_profit": shelf_profit,
        "all_core_covered": all_core_covered,
    }


def suggest_purchases(items, scanned_listings, limit=12, triage_state=None):
    """
    Cross-reference available owned inventory against live scanned eBay listings
    using compat.py and shelf-aware local_flip economics.
    """
    avail = available_items(items)
    if not avail or not scanned_listings:
        return []

    import triage as _triage
    tri = triage_state if triage_state is not None else _triage.load_triage()

    avail_by_cat = {}
    for it in avail:
        avail_by_cat.setdefault(it["category"], []).append(it)

    owned_ram_types = {it["ram_type"] for it in avail_by_cat.get("ram", []) if it.get("ram_type")}
    owned_cpus = avail_by_cat.get("cpu", [])
    owned_mobos = avail_by_cat.get("mobo", [])
    owned_gpus = avail_by_cat.get("gpu", [])
    owned_platforms = set()
    owned_platform_ddrs = set()
    for it in owned_cpus + owned_mobos:
        sp = compat.detect_specs(it["name"], it["category"])
        plat = it.get("platform") or sp.get("platform")
        if plat:
            owned_platforms.add(plat)
        ddr = it.get("ram_type") or sp.get("ddr")
        if ddr in ("DDR4", "DDR5"):
            owned_platform_ddrs.add(ddr)
        elif plat == "AM5":
            owned_platform_ddrs.add("DDR5")
        elif plat in ("AM4", "LGA1200", "LGA1151-v2"):
            owned_platform_ddrs.add("DDR4")

    needs_gpu = not owned_gpus and bool(owned_ram_types or owned_platforms)
    needs_cpu = not owned_cpus and bool(owned_mobos)
    needs_mobo = not owned_mobos and bool(owned_cpus)
    needs_ram = not owned_ram_types and bool(owned_cpus or owned_mobos)

    matches = []
    for d in scanned_listings:
        if d.get("confidence") == "none":
            continue
        iid = d.get("item_id") or d.get("listing_url") or d.get("title")
        if _triage.is_hidden(iid, d.get("price", 0), tri):
            continue
        title = d.get("title") or ""
        parts = d.get("parts") or []
        part_kinds = {p["part"] for p in parts if p.get("part")}
        flags_text = " ".join(d.get("flags") or []).lower()

        if any(bad in flags_text for bad in (
            "damaged", "not working", "for parts", "untested", "as-is", "accessory or an empty box"
        )):
            continue

        # Detect listing specs from admitted parts + title platform/DDR hints (never fabricate GPU from title).
        parts_text = " ".join(str(p.get("model") or "") for p in parts)
        l_specs = compat.detect_specs(parts_text or title)
        if not l_specs.get("platform") and title:
            t_specs = compat.detect_specs(title)
            if t_specs.get("platform"):
                l_specs["platform"] = t_specs["platform"]
            if not l_specs.get("ddr") and t_specs.get("ddr"):
                l_specs["ddr"] = t_specs["ddr"]
        if "gpu" not in part_kinds:
            l_specs["gpu_model"] = ""
        l_plat = l_specs.get("platform") or ""
        l_ddr = l_specs.get("ddr") or ""

        reasons = []
        fit_score = 0

        # Case A: User owns DDR4/DDR5 RAM -> match compatible RAM-less CPU+Mobo combos.
        if owned_ram_types and "cpu" in part_kinds and "mobo" in part_kinds and "ram" not in part_kinds:
            for ram_gen in owned_ram_types:
                ddr_ok = compat.ddr_compatible(ram_gen, l_ddr)
                if ddr_ok is True:
                    reasons.append(f"Pairs with your owned {ram_gen} RAM (listing has no RAM)")
                    fit_score += 45
                    if "ram isn't included" in flags_text:
                        fit_score += 10
                    break
                if ddr_ok is None and l_ddr == "DDR4/DDR5":
                    reasons.append(f"Possible {ram_gen} match (verify board is {ram_gen}, not DDR5/DDR4)")
                    fit_score += 15
                    break

        # Case B: User owns a CPU or Mobo -> match exact platform OR compatible standalone RAM.
        if owned_platforms and l_plat and l_plat in owned_platforms:
            if needs_mobo and "mobo" in part_kinds and "cpu" not in part_kinds:
                reasons.append(f"Compatible {l_plat} motherboard for your owned CPU")
                fit_score += 50
            elif needs_cpu and "cpu" in part_kinds and "mobo" not in part_kinds:
                reasons.append(f"Compatible {l_plat} CPU for your owned motherboard")
                fit_score += 50
            else:
                reasons.append(f"Matches your {l_plat} platform")
                fit_score += 25

        # Standalone RAM listing matching owned CPU/Mobo DDR generation (RAM has no platform token).
        if needs_ram and "ram" in part_kinds and "cpu" not in part_kinds and "mobo" not in part_kinds:
            for need_ddr in owned_platform_ddrs:
                if compat.ddr_compatible(l_ddr, need_ddr) is True:
                    reasons.append(f"Compatible {need_ddr} RAM for your owned platform")
                    fit_score += 40
                    break

        # Case C: User needs a GPU to pair with owned platform or RAM.
        if needs_gpu and "gpu" in part_kinds and l_specs.get("gpu_model"):
            reasons.append(f"GPU ({l_specs['gpu_model']}) pairs with your owned parts")
            fit_score += 35

        # Case D: User owns a GPU -> needs a modern CPU+Mobo combo.
        if owned_gpus and "cpu" in part_kinds and "mobo" in part_kinds and l_plat in ("AM4", "AM5", "LGA1700"):
            reasons.append(f"{l_plat} combo pairs with your owned {owned_gpus[0]['name']}")
            fit_score += 40

        if not reasons:
            continue

        profit = float(d.get("profit") or 0.0)
        lf = d.get("local_flip") or local_flip.estimate_local_flip(d, parts, extras=d.get("extras"))
        shelf = _shelf_adjusted_economics(
            d, lf, avail_by_cat,
            target_platform=lf.get("target_platform") or l_plat,
            target_ddr=l_ddr or (next(iter(owned_ram_types), "") if owned_ram_types else ""),
        )
        local_profit = shelf["shelf_local_profit"] if lf.get("applicable") else float(lf.get("local_profit") or 0.0)
        completes_build = bool(shelf["all_core_covered"])
        if completes_build:
            fit_score += 25

        # Keep listings that beat part-out floor OR yield strong shelf-aware local flip profit.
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
            "shelf_local_profit": shelf["shelf_local_profit"],
            "cash_to_finish": shelf["cash_to_finish"],
            "owned_cost_used": shelf["owned_cost_used"],
            "est_local_sale": lf.get("est_local_sale", 0.0),
            "total_build_cost": shelf["shelf_total_cost"] if lf.get("applicable") else lf.get("total_build_cost", 0.0),
            "max_buy_price": lf.get("max_item_price", lf.get("max_buy_price", 0.0)),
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


def load_builds(path=None):
    path = BUILDS_FILE if path is None else path
    with _LOCK:
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []


def save_builds(builds, path=None):
    path = BUILDS_FILE if path is None else path
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(builds, f, indent=2)
        os.replace(tmp, path)


def _normalize_allocations(raw):
    out = []
    for entry in (raw or []):
        if isinstance(entry, str) and entry.strip():
            out.append({"id": entry.strip(), "qty": 1})
        elif isinstance(entry, dict) and entry.get("id"):
            try:
                qty = max(1, int(entry.get("qty") or 1))
            except (TypeError, ValueError):
                qty = 1
            out.append({"id": str(entry["id"]).strip(), "qty": qty})
    return out


def allocate_inventory_for_build(build_id, allocations, inv_path=None):
    """
    Reserve specified shelf quantities into `in_build` status linked to `build_id`.
    Returns (allocated_item_ids, total_parts_cost, summary_parts_list).
    """
    allocs = _normalize_allocations(allocations)
    if not allocs:
        return [], 0.0, []
    with _LOCK:
        items = load_inventory(inv_path)
        by_id = {it["id"]: it for it in items}
        # Validate first so allocation is all-or-nothing.
        for req in allocs:
            cur = by_id.get(req["id"])
            if not cur or (cur.get("status") or "available") != "available":
                raise ValueError(f"Inventory item '{req['id']}' is not available.")
            if cur["quantity"] < req["qty"]:
                raise ValueError(f"Only {cur['quantity']} of '{cur['name']}' available.")

        allocated_ids = []
        total_cost = 0.0
        names = []
        new_items = list(items)
        for req in allocs:
            idx = next(i for i, it in enumerate(new_items) if it["id"] == req["id"])
            cur = new_items[idx]
            qty = req["qty"]
            total_cost += qty * float(cur.get("unit_cost") or 0.0)
            names.append(f"{qty}x {cur['name']}" if qty > 1 else cur["name"])
            if cur["quantity"] == qty:
                cur["status"] = "in_build"
                cur["build_id"] = build_id
                allocated_ids.append(cur["id"])
            else:
                cur["quantity"] = cur["quantity"] - qty
                split = {
                    **cur,
                    "id": uuid.uuid4().hex[:10],
                    "quantity": qty,
                    "status": "in_build",
                    "build_id": build_id,
                }
                new_items.insert(0, split)
                allocated_ids.append(split["id"])
        save_inventory(new_items, inv_path)
        return allocated_ids, round(total_cost, 2), names


def release_inventory_for_build(build_id, inv_path=None):
    """Return `in_build` inventory rows linked to build_id back to `available`."""
    if not build_id:
        return 0
    with _LOCK:
        items = load_inventory(inv_path)
        released = 0
        for it in items:
            if it.get("build_id") == build_id and it.get("status") == "in_build":
                it["status"] = "available"
                it["build_id"] = None
                released += 1
        if released:
            save_inventory(items, inv_path)
        return released


def mark_inventory_sold_for_build(build_id, inv_path=None):
    """Mark all inventory rows allocated to build_id as `sold`."""
    if not build_id:
        return 0
    with _LOCK:
        items = load_inventory(inv_path)
        marked = 0
        for it in items:
            if it.get("build_id") == build_id and it.get("status") != "sold":
                it["status"] = "sold"
                marked += 1
        if marked:
            save_inventory(items, inv_path)
        return marked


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

    combined = f"{name} {parts_summary}"
    gpu_model = str(body.get("gpu_model") or "").strip().upper()
    if not gpu_model:
        gpu_model = compat.parse_gpu_specs(combined).get("gpu_model") or ""
    platform = str(body.get("platform") or "").strip().upper()
    if not platform:
        platform = compat.detect_specs(combined).get("platform") or ""

    created_at = float(body.get("created_at") or time.time())
    listed_at = body.get("listed_at") or (time.time() if status == "listed" else None)
    sold_at = body.get("sold_at") or (time.time() if status == "sold" else None)
    days_to_sell = None
    if status == "sold" and sold_at:
        ref_start = float(listed_at or created_at)
        days_to_sell = max(0, round((float(sold_at) - ref_start) / 86400.0, 1))

    inv_ids = [str(x) for x in (body.get("inventory_item_ids") or []) if x]
    return {
        "id": existing_id or ("bld-" + uuid.uuid4().hex[:8]),
        "name": name,
        "status": status,
        "parts_summary": parts_summary,
        "gpu_model": gpu_model,
        "platform": platform,
        "inventory_item_ids": inv_ids,
        "parts_cost": round(parts_cost, 2),
        "extra_cost": round(extra_cost, 2),
        "total_cost": total_cost,
        "sale_price": round(sale_price, 2),
        "net_profit": net_profit,
        "notes": notes,
        "created_at": created_at,
        "listed_at": listed_at,
        "sold_at": sold_at,
        "days_to_sell": days_to_sell,
    }


def add_build(body, path=None, inv_path=None):
    build_id = "bld-" + uuid.uuid4().hex[:8]
    allocs = body.get("item_ids") or body.get("allocations") or []
    enriched = dict(body)
    with _LOCK:
        allocated_ids = []
        if allocs:
            allocated_ids, alloc_cost, alloc_names = allocate_inventory_for_build(
                build_id, allocs, inv_path=inv_path
            )
            enriched["inventory_item_ids"] = allocated_ids
            if not enriched.get("parts_cost"):
                enriched["parts_cost"] = alloc_cost
            if not enriched.get("parts_summary"):
                enriched["parts_summary"] = ", ".join(alloc_names)
        try:
            rec = normalize_build(enriched, existing_id=build_id)
        except ValueError:
            if allocated_ids:
                release_inventory_for_build(build_id, inv_path=inv_path)
            raise
        if rec["status"] == "sold" and allocated_ids:
            mark_inventory_sold_for_build(build_id, inv_path=inv_path)
        builds = load_builds(path)
        builds.insert(0, rec)
        save_builds(builds, path)
    return rec


def update_build(build_id, body, path=None, inv_path=None):
    with _LOCK:
        builds = load_builds(path)
        for idx, cur in enumerate(builds):
            if cur["id"] == build_id:
                merged = {**cur, **body}
                updated = normalize_build(merged, existing_id=build_id)
                builds[idx] = updated
                save_builds(builds, path)
                if updated["status"] == "sold" and updated.get("inventory_item_ids"):
                    mark_inventory_sold_for_build(build_id, inv_path=inv_path)
                return updated
    return None


def delete_build(build_id, path=None, inv_path=None):
    with _LOCK:
        builds = load_builds(path)
        target = next((b for b in builds if b["id"] == build_id), None)
        if not target:
            return False
        kept = [b for b in builds if b["id"] != build_id]
        save_builds(kept, path)
        if target.get("status") != "sold" and target.get("inventory_item_ids"):
            release_inventory_for_build(build_id, inv_path=inv_path)
    return True


def summarize_builds(builds):
    sold = [b for b in builds if b.get("status") == "sold" and b.get("net_profit") is not None]
    realized_profit = round(sum(b["net_profit"] for b in sold), 2)
    total_invested = round(sum(b.get("total_cost", 0) for b in builds), 2)
    avg_profit = round(realized_profit / len(sold), 2) if sold else 0.0
    dts = [b["days_to_sell"] for b in sold if b.get("days_to_sell") is not None]
    avg_days_to_sell = round(sum(dts) / len(dts), 1) if dts else None
    return {
        "total_builds": len(builds),
        "sold_count": len(sold),
        "realized_profit": realized_profit,
        "avg_profit": avg_profit,
        "total_invested": total_invested,
        "avg_days_to_sell": avg_days_to_sell,
    }
