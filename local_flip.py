"""
Local completed gaming PC flip valuation engine.

Models what a listing is worth when combined with remaining build parts and
sold locally (Facebook Marketplace / OfferUp) as a clean, tested gaming PC.
Also computes exact pre-tax, pre-shipping buying limits (Max BIN, Suggested
Offer, Max Auction Bid, and Headroom) to hit the user's target net profit,
and calibrates local sale baselines from actual sold builds in data/builds.json.
"""

import re
import statistics

import compat
import config

# Realistic US local Marketplace completed gaming PC sale prices
# (clean RGB tempered-glass case, 1TB NVMe, 16GB DDR4 or 32GB DDR5, matched CPU).
LOCAL_GPU_SALE_BASE = {
    # RTX 50 series
    "RTX 5090": 2950.0,
    "RTX 5080": 1850.0,
    "RTX 5070 TI": 1450.0,
    "RTX 5070": 1180.0,
    "RTX 5060 TI": 950.0,
    "RTX 5060": 780.0,
    # RTX 40 series
    "RTX 4090": 2350.0,
    "RTX 4080 SUPER": 1650.0,
    "RTX 4080": 1550.0,
    "RTX 4070 TI SUPER": 1380.0,
    "RTX 4070 TI": 1220.0,
    "RTX 4070 SUPER": 1150.0,
    "RTX 4070": 1020.0,
    "RTX 4060 TI": 820.0,
    "RTX 4060": 720.0,
    # RTX 30 series
    "RTX 3090 TI": 1350.0,
    "RTX 3090": 1250.0,
    "RTX 3080 TI": 1020.0,
    "RTX 3080": 920.0,
    "RTX 3070 TI": 800.0,
    "RTX 3070": 740.0,
    "RTX 3060 TI": 660.0,
    "RTX 3060": 600.0,
    "RTX 3050": 480.0,
    # RTX 20 / GTX 16 / GTX 10 series
    "RTX 2080 TI": 700.0,
    "RTX 2080 SUPER": 620.0,
    "RTX 2080": 590.0,
    "RTX 2070 SUPER": 570.0,
    "RTX 2070": 530.0,
    "RTX 2060 SUPER": 510.0,
    "RTX 2060": 480.0,
    "GTX 1660 TI": 440.0,
    "GTX 1660 SUPER": 430.0,
    "GTX 1660": 410.0,
    "GTX 1650 SUPER": 360.0,
    "GTX 1650": 340.0,
    "GTX 1080 TI": 560.0,
    "GTX 1080": 460.0,
    "GTX 1070 TI": 430.0,
    "GTX 1070": 390.0,
    # AMD RX 9000 / 7000 / 6000 / 5000 series
    "RX 9070 XT": 1350.0,
    "RX 9070": 1120.0,
    "RX 7900 XTX": 1480.0,
    "RX 7900 XT": 1250.0,
    "RX 7900 GRE": 1080.0,
    "RX 7800 XT": 1000.0,
    "RX 7700 XT": 860.0,
    "RX 7600 XT": 680.0,
    "RX 7600": 600.0,
    "RX 6950 XT": 1000.0,
    "RX 6900 XT": 920.0,
    "RX 6800 XT": 860.0,
    "RX 6800": 780.0,
    "RX 6750 XT": 720.0,
    "RX 6700 XT": 690.0,
    "RX 6700": 620.0,
    "RX 6650 XT": 570.0,
    "RX 6600 XT": 550.0,
    "RX 6600": 500.0,
    "RX 5700 XT": 490.0,
    "RX 5700": 450.0,
    "RX 5600 XT": 420.0,
    # Intel Arc
    "ARC B580": 650.0,
    "ARC A770": 600.0,
    "ARC A750": 520.0,
}

# Ideal GPU pairing and typical landed used acquisition cost when a listing has no GPU.
TARGET_GPU_BY_PLATFORM_TIER = {
    ("AM5", "enthusiast"): ("RTX 4070 SUPER", 520.0, 650),
    ("AM5", "high"): ("RTX 4070", 440.0, 650),
    ("AM5", "mid"): ("RTX 4060 TI", 310.0, 550),
    ("LGA1851", "enthusiast"): ("RTX 4070 SUPER", 520.0, 650),
    ("LGA1851", "high"): ("RTX 4070", 440.0, 650),
    ("LGA1700", "enthusiast"): ("RTX 4070", 440.0, 650),
    ("LGA1700", "high"): ("RTX 3080", 350.0, 750),
    ("LGA1700", "mid"): ("RTX 3070", 245.0, 650),
    ("LGA1700", "entry"): ("RTX 3060 TI", 215.0, 650),
    ("AM4", "high"): ("RTX 3080", 350.0, 750),
    ("AM4", "mid"): ("RTX 3070", 245.0, 650),
    ("AM4", "entry"): ("RTX 3060", 195.0, 550),
    ("AM4", "budget"): ("RX 6600", 145.0, 500),
    ("LGA1200", "mid"): ("RTX 3060 TI", 215.0, 650),
    ("LGA1200", "entry"): ("RTX 3060", 195.0, 550),
    ("LGA1151-v2", "entry"): ("RTX 2060", 135.0, 550),
    ("LGA1151-v2", "budget"): ("GTX 1660 SUPER", 95.0, 500),
}

# Standard platform bundle landed costs (CPU + Mobo + RAM) when buying a standalone GPU.
PLATFORM_BUNDLE_FOR_GPU_TIER = {
    "enthusiast": ("AM5", "DDR5", 370.0, "Ryzen 5 7600X + B650 + 32GB DDR5"),
    "high": ("AM4", "DDR4", 215.0, "Ryzen 5 5600X + B550 + 16GB DDR4"),
    "mid": ("AM4", "DDR4", 195.0, "Ryzen 5 5600 + B550 + 16GB DDR4"),
    "entry": ("AM4", "DDR4", 160.0, "Ryzen 5 3600 + B450 + 16GB DDR4"),
    "budget": ("AM4", "DDR4", 145.0, "Ryzen 5 3600 + B450 + 16GB DDR4"),
}

# Individual missing part landed acquisition costs (used/budget-new street cost incl. tax/ship).
PART_COMPLETION_COSTS = {
    "case": 58.0,
    "nvme": 58.0,
    "cooler": 24.0,
    "psu_550": 50.0,
    "psu_650": 62.0,
    "psu_750": 82.0,
    "psu_850": 104.0,
    "ram_16_ddr4": 34.0,
    "ram_32_ddr4": 62.0,
    "ram_32_ddr5": 92.0,
    "mobo_AM5": 130.0,
    "mobo_LGA1851": 145.0,
    "mobo_LGA1700": 98.0,
    "mobo_AM4": 74.0,
    "mobo_LGA1200": 70.0,
    "mobo_LGA1151-v2": 60.0,
    "cpu_AM5": 170.0,
    "cpu_LGA1851": 225.0,
    "cpu_LGA1700": 118.0,
    "cpu_AM4": 88.0,
    "cpu_LGA1200": 72.0,
    "cpu_LGA1151-v2": 58.0,
}

# Local Marketplace buyer price adjustments for platform/CPU/RAM appeal.
PLATFORM_SALE_ADJ = {
    "AM5": 95.0,
    "LGA1851": 90.0,
    "LGA1700": 35.0,
    "AM4": 0.0,
    "LGA1200": -30.0,
    "LGA1151-v2": -65.0,
}

_COMPLETE_PC_RE = re.compile(
    r"\b(?:gaming\s+(?:pc|desktop|computer|rig|tower)|custom\s+(?:gaming\s+)?pc|"
    r"complete\s+(?:gaming\s+)?pc|prebuilt\s+(?:gaming\s+)?pc|full\s+(?:gaming\s+)?pc|"
    r"desktop\s+(?:gaming\s+)?pc|pc\s+tower)\b",
    re.IGNORECASE,
)
_COMBO_ONLY_RE = re.compile(
    r"\b(?:combo|bundle|barebones?|mobo\s*\+\s*cpu|cpu\s*\+\s*mobo|motherboard\s+combo)\b",
    re.IGNORECASE,
)
_EXCLUDED_EXTRA_RE = {
    "case": re.compile(r"\b(?:no|without|missing)\s+(?:a\s+)?(?:pc\s+)?(?:case|chassis|tower)\b", re.I),
    "psu": re.compile(r"\b(?:no|without|missing)\s+(?:a\s+)?(?:psu|power\s+supply)\b", re.I),
    "storage": re.compile(r"\b(?:no|without|missing)\s+(?:an?\s+)?(?:ssd|hdd|nvme|storage|drive|hard\s+drive)\b", re.I),
    "cooler": re.compile(r"\b(?:no|without|missing)\s+(?:a\s+)?(?:cpu\s+)?(?:cooler|heatsink|aio|fan)\b", re.I),
}


def _psu_cost_for_wattage(min_psu_w):
    if min_psu_w >= 850:
        return PART_COMPLETION_COSTS["psu_850"], "850W Gold PSU"
    if min_psu_w >= 700:
        return PART_COMPLETION_COSTS["psu_750"], "750W Gold PSU"
    if min_psu_w >= 600:
        return PART_COMPLETION_COSTS["psu_650"], "650W Bronze/Gold PSU"
    return PART_COMPLETION_COSTS["psu_550"], "550W Bronze PSU"


def get_calibrated_sale_base(target_gpu, sold_builds=None):
    """
    Return (sale_base, source, real_sales_count) for target_gpu.
    Blends LOCAL_GPU_SALE_BASE with the median realized sale price from data/builds.json
    once at least 2 sold builds exist for that GPU model.
    """
    static_base = LOCAL_GPU_SALE_BASE.get(target_gpu, 550.0)
    if not target_gpu:
        return static_base, "static", 0
    builds = sold_builds
    if builds is None:
        try:
            import inventory
            builds = inventory.load_builds()
        except Exception:
            builds = []
    real_prices = []
    target_up = target_gpu.upper()
    for b in builds or []:
        if b.get("status") != "sold":
            continue
        sale = float(b.get("sale_price") or 0.0)
        if sale <= 0:
            continue
        b_gpu = (b.get("gpu_model") or "").upper()
        if not b_gpu:
            parsed = compat.parse_gpu_specs(f"{b.get('name') or ''} {b.get('parts_summary') or ''}")
            b_gpu = (parsed.get("gpu_model") or "").upper()
        if b_gpu == target_up:
            real_prices.append(sale)
    if len(real_prices) >= 2:
        med = statistics.median(real_prices)
        # Scale confidence from 65% real data at 2 sales up to 80% at 5+ sales.
        weight = min(0.80, 0.50 + 0.075 * len(real_prices))
        blended = round(med * weight + static_base * (1.0 - weight), 2)
        return blended, "calibrated", len(real_prices)
    return static_base, "static", len(real_prices)


def _not_applicable(landed_cost, platform=""):
    return {
        "applicable": False,
        "est_local_sale": 0.0,
        "completion_cost": 0.0,
        "total_build_cost": landed_cost,
        "local_profit": 0.0,
        "local_roi_pct": 0.0,
        "target_gpu": "",
        "target_platform": platform,
        "missing_for_build": [],
        "max_landed_cost": 0.0,
        "max_item_price": 0.0,
        "max_buy_price": 0.0,
        "max_offer_price": 0.0,
        "max_auction_bid": 0.0,
        "headroom": 0.0,
        "sale_source": "static",
        "real_sales_count": 0,
        "compat_conflict": False,
        "is_local_deal": False,
    }


def _landed_to_item_price(max_landed, shipping):
    """Convert a max landed acquisition budget into max pre-tax, pre-shipping sticker/bid price."""
    if max_landed <= 0:
        return 0.0
    if config.TAX_ON_SHIPPING:
        hammer = (max_landed / (1.0 + config.SALES_TAX_RATE)) - shipping
    else:
        hammer = (max_landed - shipping) / (1.0 + config.SALES_TAX_RATE)
    return round(max(0.0, hammer), 2)


def estimate_local_flip(listing, parts, extras=None, target_profit=None, sold_builds=None):
    """
    Estimate completed local gaming PC flip economics for a listing.

    Strictly honors scanner-admitted `parts` and `missing` exclusions: never
    fabricates a GPU or component from raw title text when the scanner rejected
    or excluded it (e.g., "EMPTY BOX RTX 3070" or "no GPU, pairs with RTX 3070").
    """
    target = config.MIN_LOCAL_FLIP_PROFIT if target_profit is None else float(target_profit)
    parts = parts or []
    extras = extras or []
    extra_names = {str(e.get("name") or "").lower() for e in extras}
    title = str(listing.get("title") or "")
    search_name = str(listing.get("search") or "").lower()
    flags_text = " ".join(listing.get("flags") or []).lower()

    price = float(listing.get("price") or 0.0)
    shipping_unknown = bool(listing.get("shipping_unknown")) or listing.get("shipping") is None
    shipping = 0.0 if listing.get("shipping") is None else float(listing.get("shipping") or 0.0)
    if "tax" in listing and listing["tax"] is not None:
        tax = float(listing["tax"])
    else:
        taxable = price + shipping if config.TAX_ON_SHIPPING else price
        tax = round(taxable * config.SALES_TAX_RATE, 2)
    landed_cost = round(price + shipping + tax, 2)

    # Reject accessories, empty boxes, broken listings, or listings with zero admitted parts.
    if not parts or any(bad in flags_text for bad in (
        "accessory or an empty box", "sold as not working", "not valued"
    )):
        return _not_applicable(landed_cost)

    missing_parts = {
        m.get("part") for m in (listing.get("missing") or [])
        if isinstance(m, dict) and m.get("part")
    }
    excluded_parts = {
        p_key for p_key, p_label in (("gpu", "gpu"), ("cpu", "cpu"), ("mobo", "motherboard"), ("ram", "ram"))
        if f"{p_label} isn't included" in flags_text
    }

    # Build hardware specs ONLY from scanner-admitted parts (never re-read GPU from raw title).
    by_part = {}
    for p in parts:
        cat = p.get("part")
        if cat and cat not in by_part and p.get("model"):
            by_part[cat] = p

    if not by_part:
        return _not_applicable(landed_cost)

    specs = {
        "ddr": "",
        "ram_gb": 0,
        "platform": "",
        "cpu_tier": "",
        "is_x3d": False,
        "gpu_model": "",
        "gpu_tier": "",
        "min_psu_w": 0,
    }
    cpu_ddr = ""
    mobo_ddr = ""
    ram_ddr = ""

    if "cpu" in by_part:
        cpu_s = compat.parse_cpu_specs(by_part["cpu"]["model"], category="cpu")
        if cpu_s:
            specs.update({k: v for k, v in cpu_s.items() if v})
            cpu_ddr = cpu_s.get("ddr") or ""
    if "mobo" in by_part:
        mobo_s = compat.parse_mobo_specs(by_part["mobo"]["model"])
        if mobo_s.get("platform"):
            specs["platform"] = mobo_s["platform"]
        mobo_ddr = mobo_s.get("ddr") or ""
    if "ram" in by_part:
        ram_s = compat.parse_ram_specs(by_part["ram"]["model"], category="ram")
        ram_ddr = ram_s.get("ddr") or ""
        if ram_s.get("ram_gb"):
            specs["ram_gb"] = ram_s["ram_gb"]
    if "gpu" in by_part and "gpu" not in missing_parts:
        gpu_s = compat.parse_gpu_specs(by_part["gpu"]["model"])
        if gpu_s:
            specs.update(gpu_s)

    # Detect concrete board/RAM or CPU/board conflicts rather than silently overwriting.
    compat_conflict = False
    if mobo_ddr and ram_ddr and compat.ddr_compatible(mobo_ddr, ram_ddr) is False:
        compat_conflict = True
    if "cpu" in by_part and "mobo" in by_part:
        cpu_plat = compat.parse_cpu_specs(by_part["cpu"]["model"], category="cpu").get("platform") or ""
        mobo_plat = compat.parse_mobo_specs(by_part["mobo"]["model"]).get("platform") or ""
        if cpu_plat and mobo_plat and cpu_plat != mobo_plat:
            compat_conflict = True

    # Board concrete DDR takes priority; otherwise RAM DDR, CPU DDR, or dual mobo DDR.
    specs["ddr"] = (
        (mobo_ddr if mobo_ddr in ("DDR4", "DDR5", "DDR3") else "")
        or ram_ddr
        or cpu_ddr
        or mobo_ddr
    )

    gpu_model = specs.get("gpu_model") or ""
    gpu_tier = specs.get("gpu_tier") or ""
    platform = specs.get("platform") or ""
    cpu_tier = specs.get("cpu_tier") or "mid"
    ddr = specs.get("ddr") or ""
    ram_gb = specs.get("ram_gb") or 0

    # If the listing has neither a known GPU nor a modern platform nor DDR4/DDR5 RAM, skip.
    if not gpu_model and platform in ("", "LGA1151-legacy") and ddr not in ("DDR4", "DDR5"):
        return _not_applicable(landed_cost, platform=platform)

    is_complete_pc = (
        search_name == "desktop"
        or str(listing.get("kind") or "").lower() == "pc"
        or (bool(_COMPLETE_PC_RE.search(title)) and not _COMBO_ONLY_RE.search(title))
    )

    missing_for_build = []
    min_psu_w = specs.get("min_psu_w") or 600

    # Case 1: Listing includes a scanner-admitted GPU.
    if gpu_model and gpu_model in LOCAL_GPU_SALE_BASE:
        target_gpu = gpu_model
        if not is_complete_pc and not platform and "cpu" not in by_part and "mobo" not in by_part:
            plat, plat_ddr, bundle_cost, bundle_label = PLATFORM_BUNDLE_FOR_GPU_TIER.get(
                gpu_tier, PLATFORM_BUNDLE_FOR_GPU_TIER["mid"]
            )
            platform = plat
            ddr = plat_ddr
            ram_gb = 32 if plat_ddr == "DDR5" else 16
            missing_for_build.append({"part": "platform_bundle", "label": bundle_label, "est_cost": bundle_cost})
        else:
            platform = platform or "AM4"
            if not ddr:
                ddr = "DDR5" if platform in ("AM5", "LGA1851") else "DDR4"
            if "cpu" not in by_part and (not is_complete_pc or "cpu" in excluded_parts):
                c_cost = PART_COMPLETION_COSTS.get(f"cpu_{platform}", 88.0)
                missing_for_build.append({"part": "cpu", "label": f"{platform} CPU", "est_cost": c_cost})
            # Complete PCs/prebuilts include a motherboard unless explicitly excluded.
            if "mobo" not in by_part and (not is_complete_pc or "mobo" in excluded_parts):
                m_cost = PART_COMPLETION_COSTS.get(f"mobo_{platform}", 74.0)
                missing_for_build.append({"part": "mobo", "label": f"{platform} Motherboard", "est_cost": m_cost})
            if "ram" not in by_part and (not is_complete_pc or "ram" in excluded_parts):
                if "DDR5" in ddr:
                    missing_for_build.append({"part": "ram", "label": "32GB DDR5 Kit", "est_cost": PART_COMPLETION_COSTS["ram_32_ddr5"]})
                    ram_gb = 32
                else:
                    missing_for_build.append({"part": "ram", "label": "16GB DDR4 Kit", "est_cost": PART_COMPLETION_COSTS["ram_16_ddr4"]})
                    ram_gb = 16
    else:
        # Case 2: Listing has CPU / Mobo / RAM without a discrete GPU.
        if not platform:
            platform = "AM5" if ddr == "DDR5" else "AM4"
        if not ddr:
            ddr = "DDR5" if platform in ("AM5", "LGA1851") else "DDR4"

        target_gpu, gpu_cost, req_psu = TARGET_GPU_BY_PLATFORM_TIER.get(
            (platform, cpu_tier),
            TARGET_GPU_BY_PLATFORM_TIER.get((platform, "mid"), ("RTX 3060 TI", 215.0, 650)),
        )
        min_psu_w = max(min_psu_w, req_psu)
        missing_for_build.append({"part": "gpu", "label": f"{target_gpu} (used)", "est_cost": gpu_cost})

        if "cpu" not in by_part and (not is_complete_pc or "cpu" in excluded_parts):
            c_cost = PART_COMPLETION_COSTS.get(f"cpu_{platform}", 88.0)
            missing_for_build.append({"part": "cpu", "label": f"{platform} CPU", "est_cost": c_cost})
        if "mobo" not in by_part and (not is_complete_pc or "mobo" in excluded_parts):
            m_cost = PART_COMPLETION_COSTS.get(f"mobo_{platform}", 74.0)
            missing_for_build.append({"part": "mobo", "label": f"{platform} Motherboard", "est_cost": m_cost})
        if "ram" not in by_part and (not is_complete_pc or "ram" in excluded_parts):
            if "DDR5" in ddr:
                missing_for_build.append({"part": "ram", "label": "32GB DDR5 Kit", "est_cost": PART_COMPLETION_COSTS["ram_32_ddr5"]})
                ram_gb = 32
            else:
                missing_for_build.append({"part": "ram", "label": "16GB DDR4 Kit", "est_cost": PART_COMPLETION_COSTS["ram_16_ddr4"]})
                ram_gb = 16

    # Chassis & support parts. Complete PCs already include case/PSU/cooler unless explicitly excluded.
    all_text = " ".join([title] + [str(l) for l in (listing.get("description") or [])])
    if not is_complete_pc:
        if not any("case" in e for e in extra_names):
            missing_for_build.append({"part": "case", "label": "RGB Tempered-Glass Case", "est_cost": PART_COMPLETION_COSTS["case"]})
        if not any("power" in e or "psu" in e for e in extra_names):
            p_cost, p_label = _psu_cost_for_wattage(min_psu_w)
            missing_for_build.append({"part": "psu", "label": p_label, "est_cost": p_cost})
        if not any("storage" in e or "ssd" in e or "nvme" in e for e in extra_names):
            missing_for_build.append({"part": "storage", "label": "1TB NVMe SSD", "est_cost": PART_COMPLETION_COSTS["nvme"]})
        if not any("cooler" in e or "aio" in e for e in extra_names):
            missing_for_build.append({"part": "cooler", "label": "Tower Air Cooler", "est_cost": PART_COMPLETION_COSTS["cooler"]})
    else:
        if _EXCLUDED_EXTRA_RE["case"].search(all_text):
            missing_for_build.append({"part": "case", "label": "RGB Tempered-Glass Case", "est_cost": PART_COMPLETION_COSTS["case"]})
        if _EXCLUDED_EXTRA_RE["psu"].search(all_text):
            p_cost, p_label = _psu_cost_for_wattage(min_psu_w)
            missing_for_build.append({"part": "psu", "label": p_label, "est_cost": p_cost})
        if _EXCLUDED_EXTRA_RE["cooler"].search(all_text):
            missing_for_build.append({"part": "cooler", "label": "Tower Air Cooler", "est_cost": PART_COMPLETION_COSTS["cooler"]})
        if _EXCLUDED_EXTRA_RE["storage"].search(all_text) or not any("storage" in e or "ssd" in e or "nvme" in e for e in extra_names):
            missing_for_build.append({"part": "storage", "label": "1TB NVMe SSD", "est_cost": PART_COMPLETION_COSTS["nvme"]})

    # Compute projected local Marketplace sale price (calibrated from sold builds when >= 2 sales exist).
    base_sale, sale_source, real_sales_count = get_calibrated_sale_base(target_gpu, sold_builds=sold_builds)
    plat_adj = PLATFORM_SALE_ADJ.get(platform, 0.0)
    x3d_bonus = 75.0 if specs.get("is_x3d") else 0.0
    ram_bonus = 35.0 if ram_gb >= 32 and platform not in ("AM5", "LGA1851") else 0.0
    est_local_sale = round(max(250.0, base_sale + plat_adj + x3d_bonus + ram_bonus), 2)

    completion_cost = round(sum(m["est_cost"] for m in missing_for_build), 2)
    total_build_cost = round(landed_cost + completion_cost, 2)
    local_profit = round(est_local_sale - total_build_cost, 2)
    local_roi_pct = round((local_profit / total_build_cost) * 100.0, 1) if total_build_cost > 0 else 0.0

    # Pre-calculated buying limits to hit target local flip profit.
    build_max_landed = round(max(0.0, est_local_sale - completion_cost - target), 2)
    max_landed_cost = build_max_landed

    # Prevent phantom assembly margin on single non-GPU commodity parts (e.g. a retail $30 RAM stick
    # or $74 B450 board must not get a $50 max buy or fire as a local deal at full retail price).
    is_single_commodity = (not is_complete_pc) and ("gpu" not in by_part) and (len(by_part) == 1)
    if is_single_commodity:
        only_cat = next(iter(by_part))
        only_row = by_part[only_cat]
        part_market = float(only_row.get("value") or 0.0)
        if only_cat == "ram":
            street_ref = PART_COMPLETION_COSTS["ram_32_ddr5"] if "DDR5" in ddr else (
                PART_COMPLETION_COSTS["ram_32_ddr4"] if ram_gb >= 32 else PART_COMPLETION_COSTS["ram_16_ddr4"]
            )
        elif only_cat == "mobo":
            street_ref = PART_COMPLETION_COSTS.get(f"mobo_{platform}", 74.0)
        else:
            street_ref = PART_COMPLETION_COSTS.get(f"cpu_{platform}", 88.0)
        cap_ref = part_market if part_market > 0 else street_ref
        # Require at least a real discount below standalone street/market replacement cost.
        max_landed_cost = round(min(build_max_landed, cap_ref * 0.92), 2)

    max_item_price = _landed_to_item_price(max_landed_cost, shipping)
    max_offer_price = round(max(0.0, max_item_price * 0.90), 2)
    max_auction_bid = max_item_price
    headroom = round(max_item_price - price, 2)

    flip_ready = bool(listing.get("flip_ready", True))
    is_local_deal = bool(
        flip_ready
        and not compat_conflict
        and not shipping_unknown
        and local_profit >= target
        and headroom >= 0.0
    )

    return {
        "applicable": True,
        "est_local_sale": est_local_sale,
        "completion_cost": completion_cost,
        "total_build_cost": total_build_cost,
        "local_profit": local_profit,
        "local_roi_pct": local_roi_pct,
        "target_gpu": target_gpu,
        "target_platform": platform,
        "missing_for_build": missing_for_build,
        "max_landed_cost": max_landed_cost,
        "max_item_price": max_item_price,
        "max_buy_price": max_item_price,
        "max_offer_price": max_offer_price,
        "max_auction_bid": max_auction_bid,
        "headroom": headroom,
        "sale_source": sale_source,
        "real_sales_count": real_sales_count,
        "compat_conflict": compat_conflict,
        "is_local_deal": is_local_deal,
    }
