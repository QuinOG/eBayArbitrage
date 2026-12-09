"""
Local completed gaming PC flip valuation engine.

Models what a listing is worth when combined with remaining build parts and
sold locally (Facebook Marketplace / OfferUp) as a clean, tested gaming PC.
Also computes exact buying limits (max Buy It Now, max Best Offer, max Auction Bid)
to hit the user's target net local flip profit.
"""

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

# Ideal GPU pairing and typical used eBay acquisition cost when a listing has no GPU.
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

# Standard platform bundle costs (CPU + Mobo + RAM) when buying a standalone GPU.
PLATFORM_BUNDLE_FOR_GPU_TIER = {
    "enthusiast": ("AM5", "DDR5", 370.0, "Ryzen 5 7600X + B650 + 32GB DDR5"),
    "high": ("AM4", "DDR4", 215.0, "Ryzen 5 5600X + B550 + 16GB DDR4"),
    "mid": ("AM4", "DDR4", 195.0, "Ryzen 5 5600 + B550 + 16GB DDR4"),
    "entry": ("AM4", "DDR4", 160.0, "Ryzen 5 3600 + B450 + 16GB DDR4"),
    "budget": ("AM4", "DDR4", 145.0, "Ryzen 5 3600 + B450 + 16GB DDR4"),
}

# Individual missing part acquisition costs (used/budget-new street cost).
PART_COMPLETION_COSTS = {
    "case": 55.0,
    "nvme": 55.0,
    "cooler": 22.0,
    "psu_550": 48.0,
    "psu_650": 58.0,
    "psu_750": 78.0,
    "psu_850": 98.0,
    "ram_16_ddr4": 32.0,
    "ram_32_ddr4": 58.0,
    "ram_32_ddr5": 88.0,
    "mobo_AM5": 125.0,
    "mobo_LGA1851": 140.0,
    "mobo_LGA1700": 95.0,
    "mobo_AM4": 70.0,
    "mobo_LGA1200": 68.0,
    "mobo_LGA1151-v2": 58.0,
    "cpu_AM5": 165.0,
    "cpu_LGA1851": 220.0,
    "cpu_LGA1700": 115.0,
    "cpu_AM4": 85.0,
    "cpu_LGA1200": 70.0,
    "cpu_LGA1151-v2": 55.0,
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


def _psu_cost_for_wattage(min_psu_w):
    if min_psu_w >= 850:
        return PART_COMPLETION_COSTS["psu_850"], "850W Gold PSU"
    if min_psu_w >= 700:
        return PART_COMPLETION_COSTS["psu_750"], "750W Gold PSU"
    if min_psu_w >= 600:
        return PART_COMPLETION_COSTS["psu_650"], "650W Bronze/Gold PSU"
    return PART_COMPLETION_COSTS["psu_550"], "550W Bronze PSU"


def estimate_local_flip(listing, parts, extras=None, target_profit=None):
    """
    Estimate completed local gaming PC flip economics for a listing.

    listing: dict with price, shipping, tax (or computes landed cost from price + shipping + tax).
    parts:   list of scored part dicts from scanner.py.
    extras:  optional list of detected extras (cooler, psu, storage, case).
    """
    target = config.MIN_LOCAL_FLIP_PROFIT if target_profit is None else float(target_profit)
    parts = parts or []
    extras = extras or []
    extra_names = {str(e.get("name") or "").lower() for e in extras}
    is_desktop = str(listing.get("search") or "").lower() == "desktop"

    price = float(listing.get("price") or 0.0)
    shipping = float(listing.get("shipping") or 0.0)
    if "tax" in listing and listing["tax"] is not None:
        tax = float(listing["tax"])
    else:
        taxable = price + shipping if config.TAX_ON_SHIPPING else price
        tax = round(taxable * config.SALES_TAX_RATE, 2)
    landed_cost = round(price + shipping + tax, 2)

    # Gather identified parts and specs from the listing.
    by_part = {}
    for p in parts:
        cat = p.get("part")
        if cat and cat not in by_part and p.get("model"):
            by_part[cat] = p

    combined_text = " ".join(
        [str(listing.get("title") or "")] + [str(p.get("model") or "") for p in parts]
    )
    specs = compat.detect_specs(combined_text)
    if "cpu" in by_part:
        cpu_s = compat.parse_cpu_specs(by_part["cpu"]["model"], category="cpu")
        if cpu_s:
            specs.update({k: v for k, v in cpu_s.items() if v})
    if "mobo" in by_part:
        mobo_s = compat.parse_mobo_specs(by_part["mobo"]["model"])
        if mobo_s.get("platform"):
            specs["platform"] = mobo_s["platform"]
        if mobo_s.get("ddr") in ("DDR4", "DDR5", "DDR3"):
            specs["ddr"] = mobo_s["ddr"]
    if "ram" in by_part:
        ram_s = compat.parse_ram_specs(by_part["ram"]["model"], category="ram")
        if ram_s.get("ddr"):
            specs["ddr"] = ram_s["ddr"]
        if ram_s.get("ram_gb"):
            specs["ram_gb"] = ram_s["ram_gb"]
    if "gpu" in by_part:
        gpu_s = compat.parse_gpu_specs(by_part["gpu"]["model"])
        if gpu_s:
            specs.update(gpu_s)

    gpu_model = specs.get("gpu_model") or ""
    gpu_tier = specs.get("gpu_tier") or ""
    platform = specs.get("platform") or ""
    cpu_tier = specs.get("cpu_tier") or "mid"
    ddr = specs.get("ddr") or ""
    ram_gb = specs.get("ram_gb") or 0

    # If the listing has neither a known GPU nor a modern platform nor DDR4/DDR5 RAM, skip.
    if not gpu_model and platform in ("", "LGA1151-legacy") and ddr not in ("DDR4", "DDR5"):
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
            "max_buy_price": 0.0,
            "max_offer_price": 0.0,
            "max_auction_bid": 0.0,
            "is_local_deal": False,
        }

    missing_for_build = []
    min_psu_w = specs.get("min_psu_w") or 600

    # Case 1: Listing includes a GPU.
    if gpu_model and gpu_model in LOCAL_GPU_SALE_BASE:
        target_gpu = gpu_model
        if not platform and not by_part.get("cpu") and not by_part.get("mobo"):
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
            if "cpu" not in by_part:
                c_cost = PART_COMPLETION_COSTS.get(f"cpu_{platform}", 85.0)
                missing_for_build.append({"part": "cpu", "label": f"{platform} CPU", "est_cost": c_cost})
            if "mobo" not in by_part:
                m_cost = PART_COMPLETION_COSTS.get(f"mobo_{platform}", 75.0)
                missing_for_build.append({"part": "mobo", "label": f"{platform} Motherboard", "est_cost": m_cost})
            if "ram" not in by_part:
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

        if "cpu" not in by_part:
            c_cost = PART_COMPLETION_COSTS.get(f"cpu_{platform}", 85.0)
            missing_for_build.append({"part": "cpu", "label": f"{platform} CPU", "est_cost": c_cost})
        if "mobo" not in by_part:
            m_cost = PART_COMPLETION_COSTS.get(f"mobo_{platform}", 75.0)
            missing_for_build.append({"part": "mobo", "label": f"{platform} Motherboard", "est_cost": m_cost})
        if "ram" not in by_part:
            if "DDR5" in ddr:
                missing_for_build.append({"part": "ram", "label": "32GB DDR5 Kit", "est_cost": PART_COMPLETION_COSTS["ram_32_ddr5"]})
                ram_gb = 32
            else:
                missing_for_build.append({"part": "ram", "label": "16GB DDR4 Kit", "est_cost": PART_COMPLETION_COSTS["ram_16_ddr4"]})
                ram_gb = 16

    # Chassis & support parts (Desktops already include case/PSU/cooler unless missing).
    if not is_desktop:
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
        if not any("storage" in e or "ssd" in e or "nvme" in e for e in extra_names):
            missing_for_build.append({"part": "storage", "label": "1TB NVMe SSD", "est_cost": PART_COMPLETION_COSTS["nvme"]})

    # Compute projected local Marketplace sale price.
    base_sale = LOCAL_GPU_SALE_BASE.get(target_gpu, 550.0)
    plat_adj = PLATFORM_SALE_ADJ.get(platform, 0.0)
    x3d_bonus = 75.0 if specs.get("is_x3d") else 0.0
    ram_bonus = 35.0 if ram_gb >= 32 and platform not in ("AM5", "LGA1851") else 0.0
    est_local_sale = round(max(250.0, base_sale + plat_adj + x3d_bonus + ram_bonus), 2)

    completion_cost = round(sum(m["est_cost"] for m in missing_for_build), 2)
    total_build_cost = round(landed_cost + completion_cost, 2)
    local_profit = round(est_local_sale - total_build_cost, 2)
    local_roi_pct = round((local_profit / total_build_cost) * 100.0, 1) if total_build_cost > 0 else 0.0

    # Pre-calculated buying limits to hit target local flip profit.
    max_buy_landed = round(max(0.0, est_local_sale - completion_cost - target), 2)
    max_offer_price = round(max(0.0, max_buy_landed * 0.88), 2)
    # Convert max landed cost back to max hammer bid (before tax & shipping).
    if config.TAX_ON_SHIPPING:
        max_hammer = (max_buy_landed / (1.0 + config.SALES_TAX_RATE)) - shipping
    else:
        max_hammer = (max_buy_landed - shipping) / (1.0 + config.SALES_TAX_RATE)
    max_auction_bid = round(max(0.0, max_hammer), 2)

    flip_ready = bool(listing.get("flip_ready", True))
    is_local_deal = bool(flip_ready and local_profit >= target)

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
        "max_buy_price": max_buy_landed,
        "max_offer_price": max_offer_price,
        "max_auction_bid": max_auction_bid,
        "is_local_deal": is_local_deal,
    }
