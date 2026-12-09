"""
Shared PC hardware specification parser and compatibility engine.

Used by local_flip.py, inventory.py, scanner.py, and alerts.py so platform,
DDR generation, GPU tier, and PSU sizing are consistent everywhere.
"""

import re

# Ordered longest/most-specific suffix first so "RTX 3060 Ti" matches before "RTX 3060".
GPU_CATALOG = [
    # NVIDIA RTX 50 series
    ("RTX 5090", "enthusiast", 575, 1000),
    ("RTX 5080", "enthusiast", 360, 850),
    ("RTX 5070 TI", "enthusiast", 300, 750),
    ("RTX 5070", "high", 250, 650),
    ("RTX 5060 TI", "high", 180, 600),
    ("RTX 5060", "mid", 150, 550),
    # NVIDIA RTX 40 series
    ("RTX 4090", "enthusiast", 450, 850),
    ("RTX 4080 SUPER", "enthusiast", 320, 750),
    ("RTX 4080", "enthusiast", 320, 750),
    ("RTX 4070 TI SUPER", "enthusiast", 285, 750),
    ("RTX 4070 TI", "enthusiast", 285, 750),
    ("RTX 4070 SUPER", "high", 220, 650),
    ("RTX 4070", "high", 200, 650),
    ("RTX 4060 TI", "mid", 165, 550),
    ("RTX 4060", "mid", 115, 550),
    # NVIDIA RTX 30 series
    ("RTX 3090 TI", "enthusiast", 450, 850),
    ("RTX 3090", "enthusiast", 350, 850),
    ("RTX 3080 TI", "enthusiast", 350, 850),
    ("RTX 3080", "high", 320, 750),
    ("RTX 3070 TI", "high", 290, 750),
    ("RTX 3070", "high", 220, 650),
    ("RTX 3060 TI", "mid", 200, 650),
    ("RTX 3060", "mid", 170, 550),
    ("RTX 3050", "entry", 130, 500),
    # NVIDIA RTX 20 / GTX 16 series
    ("RTX 2080 TI", "high", 250, 650),
    ("RTX 2080 SUPER", "mid", 250, 650),
    ("RTX 2080", "mid", 215, 650),
    ("RTX 2070 SUPER", "mid", 215, 650),
    ("RTX 2070", "mid", 175, 550),
    ("RTX 2060 SUPER", "entry", 175, 550),
    ("RTX 2060", "entry", 160, 550),
    ("GTX 1660 TI", "entry", 120, 500),
    ("GTX 1660 SUPER", "entry", 125, 500),
    ("GTX 1660", "entry", 120, 500),
    ("GTX 1650 SUPER", "budget", 100, 450),
    ("GTX 1650", "budget", 75, 450),
    ("GTX 1080 TI", "mid", 250, 650),
    ("GTX 1080", "entry", 180, 550),
    ("GTX 1070 TI", "entry", 180, 550),
    ("GTX 1070", "budget", 150, 500),
    # AMD RX 9000 / 7000 / 6000 / 5000 series
    ("RX 9070 XT", "enthusiast", 304, 750),
    ("RX 9070", "high", 220, 650),
    ("RX 7900 XTX", "enthusiast", 355, 850),
    ("RX 7900 XT", "enthusiast", 315, 750),
    ("RX 7900 GRE", "high", 260, 750),
    ("RX 7800 XT", "high", 263, 750),
    ("RX 7700 XT", "high", 245, 700),
    ("RX 7600 XT", "mid", 190, 600),
    ("RX 7600", "mid", 165, 550),
    ("RX 6950 XT", "enthusiast", 335, 850),
    ("RX 6900 XT", "high", 300, 750),
    ("RX 6800 XT", "high", 300, 750),
    ("RX 6800", "high", 250, 650),
    ("RX 6750 XT", "mid", 250, 650),
    ("RX 6700 XT", "mid", 230, 650),
    ("RX 6700", "mid", 175, 600),
    ("RX 6650 XT", "mid", 180, 550),
    ("RX 6600 XT", "mid", 160, 550),
    ("RX 6600", "entry", 132, 500),
    ("RX 5700 XT", "entry", 225, 650),
    ("RX 5700", "entry", 180, 600),
    ("RX 5600 XT", "budget", 150, 500),
    # Intel Arc
    ("ARC B580", "mid", 190, 600),
    ("ARC A770", "mid", 225, 650),
    ("ARC A750", "entry", 225, 600),
]

_GPU_PATTERNS = []
for _model, _tier, _tdp, _psu in GPU_CATALOG:
    # Allow flexible whitespace or no space before Ti/XT/Super (e.g. "RTX 3060Ti", "RX 6700XT").
    parts = _model.split()
    pat = r"\b" + parts[0] + r"[\s-]*" + parts[1]
    for extra in parts[2:]:
        pat += r"[\s-]*" + extra
    pat += r"\b"
    _GPU_PATTERNS.append((re.compile(pat, re.IGNORECASE), _model, _tier, _tdp, _psu))


_RYZEN_RE = re.compile(
    r"\b(?:ryzen\s*[3579]?\s*(?:pro\s*)?)?([1-9]\d{3})(x3d|xt|x|g|ge|f)?\b",
    re.IGNORECASE,
)
_INTEL_CORE_RE = re.compile(
    r"\b(?:core\s*)?i([3579])[\s-]?(\d{4,5})(ks|kf|k|f|t)?\b",
    re.IGNORECASE,
)
_CORE_ULTRA_RE = re.compile(
    r"\bcore\s*ultra\s*([579])\s*(\d{3})(k|kf|f|t)?\b",
    re.IGNORECASE,
)

# Chipsets allow trailing board-variant letters like B550M, B650E, Z690-A, X570S.
_CHIPSET_RULES = [
    (re.compile(r"\b(?:A620|B650E?|X670E?|B850|X870E?)[A-Z0-9-]*\b", re.I), "AM5", "DDR5"),
    (re.compile(r"\b(?:A320|B350|X370|B450|X470|A520|B550|X570)[A-Z0-9-]*\b", re.I), "AM4", "DDR4"),
    (re.compile(r"\b(?:B860|Z890)[A-Z0-9-]*\b", re.I), "LGA1851", "DDR5"),
    (re.compile(r"\b(?:H610|B660|H670|Z690|B760|H770|Z790)[A-Z0-9-]*\b", re.I), "LGA1700", "DDR4/DDR5"),
    (re.compile(r"\b(?:H410|B460|H470|Z490|H510|B560|H570|Z590)[A-Z0-9-]*\b", re.I), "LGA1200", "DDR4"),
    (re.compile(r"\b(?:H310|B360|B365|H370|Z370|Z390)[A-Z0-9-]*\b", re.I), "LGA1151-v2", "DDR4"),
]

_DDR_RE = re.compile(r"\b(DDR[345])\b", re.IGNORECASE)
_DDR_SHORT_RE = re.compile(r"\bD([45])\b", re.IGNORECASE)
_KIT_RAM_RE = re.compile(r"\b([1-8])\s*x\s*(\d{1,3})\s*GB\b", re.IGNORECASE)
_SINGLE_RAM_RE = re.compile(r"\b(8|16|24|32|48|64|96|128)\s*GB\b", re.IGNORECASE)


def parse_gpu_specs(text):
    """Return {"gpu_model", "gpu_tier", "gpu_tdp_w", "min_psu_w"} or empty dict."""
    if not text:
        return {}
    for rx, model, tier, tdp, psu in _GPU_PATTERNS:
        if rx.search(text):
            return {
                "gpu_model": model,
                "gpu_tier": tier,
                "gpu_tdp_w": tdp,
                "min_psu_w": psu,
            }
    return {}


def parse_cpu_specs(text, category=""):
    """Return {"platform", "ddr", "cpu_tier", "is_x3d"} or empty dict."""
    if not text:
        return {}
    s = str(text)

    # Intel Core Ultra 200 (LGA1851)
    m_ultra = _CORE_ULTRA_RE.search(s)
    if m_ultra:
        tier_num = int(m_ultra.group(1))
        return {
            "platform": "LGA1851",
            "ddr": "DDR5",
            "cpu_tier": "enthusiast" if tier_num >= 9 else "high",
            "is_x3d": False,
        }

    # Intel Core i3/i5/i7/i9
    m_intel = _INTEL_CORE_RE.search(s)
    if m_intel:
        i_tier = int(m_intel.group(1))
        num = int(m_intel.group(2))
        gen = num // 1000
        if gen in (12, 13, 14):
            cpu_tier = "enthusiast" if i_tier >= 9 else ("high" if i_tier >= 7 else ("mid" if i_tier >= 5 else "entry"))
            return {"platform": "LGA1700", "ddr": "DDR4/DDR5", "cpu_tier": cpu_tier, "is_x3d": False}
        if gen in (10, 11):
            cpu_tier = "mid" if i_tier >= 5 else "entry"
            return {"platform": "LGA1200", "ddr": "DDR4", "cpu_tier": cpu_tier, "is_x3d": False}
        if gen in (8, 9):
            cpu_tier = "entry" if i_tier >= 5 else "budget"
            return {"platform": "LGA1151-v2", "ddr": "DDR4", "cpu_tier": cpu_tier, "is_x3d": False}
        if gen <= 7:
            return {"platform": "LGA1151-legacy", "ddr": "DDR4" if gen >= 6 else "DDR3", "cpu_tier": "legacy", "is_x3d": False}

    # AMD Ryzen (require "ryzen" or cpu/combo context so GPU numbers like "3060" or "6700" never match)
    has_ryzen_word = bool(re.search(r"\bryzen\b", s, re.I))
    if has_ryzen_word or category == "cpu":
        # Strip GPU strings before matching bare 4-digit Ryzen models in cpu context.
        cleaned = re.sub(r"\b(?:rtx|gtx|gt|rx)\s*-?\s*\d{3,4}(?:\s*(?:ti|super|xt|xtx|gre))*\b", " ", s, flags=re.I)
        for m in _RYZEN_RE.finditer(cleaned):
            num = int(m.group(1))
            suf = (m.group(2) or "").upper()
            series = num // 1000
            second = (num // 100) % 10
            if series in (7, 8, 9) and second in (5, 6, 7, 8, 9):
                is_x3d = suf == "X3D"
                cpu_tier = "enthusiast" if (is_x3d or second >= 9) else ("high" if second >= 7 else "mid")
                return {"platform": "AM5", "ddr": "DDR5", "cpu_tier": cpu_tier, "is_x3d": is_x3d}
            if series in (3, 4, 5) and second in (1, 2, 3, 4, 5, 6, 7, 8, 9):
                is_x3d = suf == "X3D"
                if series == 5:
                    cpu_tier = "high" if (is_x3d or second >= 7) else "mid"
                elif series == 4:
                    cpu_tier = "entry"
                else:
                    cpu_tier = "entry" if second >= 5 else "budget"
                return {"platform": "AM4", "ddr": "DDR4", "cpu_tier": cpu_tier, "is_x3d": is_x3d}
            if series in (1, 2) and second in (2, 3, 4, 5, 6, 7, 8):
                return {"platform": "AM4", "ddr": "DDR4", "cpu_tier": "budget", "is_x3d": False}

    return {}


def parse_mobo_specs(text):
    """Return {"platform", "ddr", "form_factor"} or empty dict."""
    if not text:
        return {}
    s = str(text)
    out = {}
    for rx, plat, ddr in _CHIPSET_RULES:
        if rx.search(s):
            out["platform"] = plat
            out["ddr"] = ddr
            break
    # Explicit socket mentions (e.g. "AM5 Motherboard", "LGA 1700")
    if "platform" not in out:
        if re.search(r"\bAM5\b", s, re.I):
            out["platform"], out["ddr"] = "AM5", "DDR5"
        elif re.search(r"\bAM4\b", s, re.I):
            out["platform"], out["ddr"] = "AM4", "DDR4"
        elif re.search(r"\bLGA\s*1700\b", s, re.I):
            out["platform"], out["ddr"] = "LGA1700", "DDR4/DDR5"
        elif re.search(r"\bLGA\s*1200\b", s, re.I):
            out["platform"], out["ddr"] = "LGA1200", "DDR4"

    # Refine LGA1700 DDR4 vs DDR5 if explicitly mentioned in board name
    if out.get("ddr") == "DDR4/DDR5":
        m_ddr = _DDR_RE.search(s)
        if m_ddr:
            out["ddr"] = m_ddr.group(1).upper()
        else:
            m_short = _DDR_SHORT_RE.search(s)
            if m_short:
                out["ddr"] = f"DDR{m_short.group(1)}"

    if re.search(r"\b(?:mini[-\s]?itx|itx)\b", s, re.I):
        out["form_factor"] = "ITX"
    elif re.search(r"\b(?:micro[-\s]?atx|m[-\s]?atx)\b", s, re.I) or re.search(r"\b[ABHXZ]\d{3}M\b", s, re.I):
        out["form_factor"] = "mATX"
    elif re.search(r"\bATX\b", s, re.I):
        out["form_factor"] = "ATX"
    return out


def parse_ram_specs(text, category=""):
    """Return {"ddr", "ram_gb"}."""
    if not text:
        return {}
    s = str(text)
    out = {}
    m_ddr = _DDR_RE.search(s)
    if m_ddr:
        out["ddr"] = m_ddr.group(1).upper()

    # Strip GPU VRAM and storage sizes before reading RAM GB unless category == "ram".
    cleaned = s
    if category != "ram":
        cleaned = re.sub(
            r"\b(?:rtx|gtx|gt|rx|arc)\s*-?\s*\d{3,4}(?:\s*(?:ti|super|xt|xtx|gre))*\s*\d{1,2}\s*gb\b(?!\s*ddr)",
            " ",
            cleaned,
            flags=re.I,
        )
        cleaned = re.sub(r"\b\d+(?:\.\d+)?\s*(?:gb|tb)\s*(?:nvme|ssd|hdd|m\.2|sata)\b", " ", cleaned, flags=re.I)

    m_kit = _KIT_RAM_RE.search(cleaned)
    if m_kit:
        sticks = int(m_kit.group(1))
        stick_gb = int(m_kit.group(2))
        out["sticks"] = sticks
        out["stick_gb"] = stick_gb
        out["ram_gb"] = sticks * stick_gb
    else:
        # Prefer GB right next to DDR4/DDR5 or RAM, else any standard RAM size when category == "ram".
        m_near = re.search(r"\b(8|16|24|32|48|64|96|128)\s*GB\s*(?:DDR[345]|RAM|MEMORY)\b|\bDDR[345]\s*(?:\d{4}\s*)?(8|16|24|32|48|64|96|128)\s*GB\b", cleaned, re.I)
        if m_near:
            out["ram_gb"] = int(m_near.group(1) or m_near.group(2))
        elif category == "ram":
            m_single = _SINGLE_RAM_RE.search(cleaned)
            if m_single:
                out["ram_gb"] = int(m_single.group(1))
    return out


def parse_psu_wattage(text):
    """Extract PSU wattage (e.g., 650 from 'EVGA 650W Gold') or None."""
    if not text:
        return None
    m = re.search(r"\b([3-9]\d{2}|1[0-6]\d{2})\s*W\b", str(text), re.I)
    return int(m.group(1)) if m else None


def detect_specs(text, category=""):
    """Unified hardware spec detection across CPU, motherboard, RAM, and GPU."""
    specs = {
        "ddr": "",
        "ram_gb": 0,
        "sticks": 0,
        "stick_gb": 0,
        "platform": "",
        "cpu_tier": "",
        "is_x3d": False,
        "gpu_model": "",
        "gpu_tier": "",
        "min_psu_w": 0,
        "form_factor": "",
    }
    if not text:
        return specs

    gpu = parse_gpu_specs(text)
    mobo = parse_mobo_specs(text)
    cpu = parse_cpu_specs(text, category=category)
    ram = parse_ram_specs(text, category=category)

    specs.update(gpu)
    if mobo.get("form_factor"):
        specs["form_factor"] = mobo["form_factor"]
    if cpu.get("cpu_tier"):
        specs["cpu_tier"] = cpu["cpu_tier"]
        specs["is_x3d"] = cpu["is_x3d"]

    # Platform precedence: explicit mobo chipset or CPU socket.
    specs["platform"] = mobo.get("platform") or cpu.get("platform") or ""

    # DDR precedence: explicit board DDR > explicit RAM DDR > CPU DDR > mobo DDR.
    # Keep board DDR authoritative when the board states a concrete generation so
    # an incompatible RAM stick doesn't hide a board/RAM conflict.
    board_ddr = mobo.get("ddr") if mobo.get("ddr") in ("DDR4", "DDR5", "DDR3") else ""
    specs["ddr"] = board_ddr or ram.get("ddr") or cpu.get("ddr") or mobo.get("ddr") or ""
    specs["ram_gb"] = ram.get("ram_gb") or 0
    specs["sticks"] = ram.get("sticks") or 0
    specs["stick_gb"] = ram.get("stick_gb") or 0
    return specs


def ddr_compatible(ddr_a, ddr_b):
    """True/False/None (None = unknown / needs D4 vs D5 verification) for two DDR specs."""
    if not ddr_a or not ddr_b:
        return None
    set_a = {x.strip().upper() for x in str(ddr_a).split("/") if x.strip()}
    set_b = {x.strip().upper() for x in str(ddr_b).split("/") if x.strip()}
    if not set_a or not set_b:
        return None
    if not (set_a & set_b):
        return False
    # Concrete single-gen RAM vs unspecified dual-gen board/CPU (e.g. DDR4 vs DDR4/DDR5)
    # cannot be assumed compatible without verifying the board's exact DDR variant.
    if (len(set_a) == 1) != (len(set_b) == 1):
        return None
    return True


def check_compatibility(specs_a, specs_b):
    """
    Compare two spec dicts.
    Returns (status, reason) where status is 'compatible', 'incompatible', or 'unknown'.
    """
    plat_a = specs_a.get("platform") or ""
    plat_b = specs_b.get("platform") or ""
    if plat_a and plat_b and plat_a != plat_b:
        return "incompatible", f"Platform mismatch ({plat_a} vs {plat_b})"

    ddr_ok = ddr_compatible(specs_a.get("ddr") or "", specs_b.get("ddr") or "")
    if ddr_ok is False:
        return "incompatible", f"Memory mismatch ({specs_a.get('ddr')} vs {specs_b.get('ddr')})"

    if (plat_a and plat_b and plat_a == plat_b) or ddr_ok is True:
        return "compatible", "Platform and memory match"

    return "unknown", "Insufficient platform/DDR details"
