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


# ------------------------------------------------------------------
# Per-constraint build compatibility (fits / conflict / needs_verification)
# ------------------------------------------------------------------
# check_build() is the single constraint engine for inventory suggestions,
# purchase matching and build planning. Every check returns one of three
# statuses with the exact reason. Missing evidence (BIOS version, case
# dimensions, PSU connectors) is never treated as a confirmed fit.

FITS = "fits"
CONFLICT = "conflict"
NEEDS_VERIFICATION = "needs_verification"

BUILD_CATEGORIES = ("cpu", "mobo", "ram", "gpu", "psu", "case", "cooler", "storage")
CORE_CATEGORIES = ("cpu", "mobo", "ram", "gpu")

# Spec override keys a caller may pass in part["specs"] (or top level) to supply
# evidence the name parser cannot read.
SPEC_KEYS = (
    "platform", "chipset", "ddr", "form_factor", "memory_slots", "max_memory_gb", "m2_slots",
    "bios_verified", "bios_version", "has_igpu", "sticks", "stick_gb", "ram_gb", "ecc",
    "registered", "module_form", "psu_w", "connectors", "power_connectors", "length_mm",
    "max_gpu_length_mm", "max_cooler_height_mm", "height_mm", "sockets", "radiator_mm",
    "radiator_support_mm", "supports_form_factors", "psu_form_factor", "interface",
)

_CHIPSET_GEN = {}
for _gen, _names in (
    ("am4_300", ("A320", "B350", "X370")),
    ("am4_400", ("B450", "X470")),
    ("am4_500", ("A520", "B550", "X570")),
    ("am5_600", ("A620", "B650", "B650E", "X670", "X670E")),
    ("am5_800", ("B840", "B850", "X870", "X870E")),
    ("intel_300", ("H310", "B360", "B365", "H370", "Z370", "Z390")),
    ("intel_400", ("H410", "B460", "H470", "Z490")),
    ("intel_500", ("H510", "B560", "H570", "Z590")),
    ("intel_600", ("H610", "B660", "H670", "Z690")),
    ("intel_700", ("B760", "H770", "Z790")),
    ("intel_800", ("B860", "Z890")),
):
    for _n in _names:
        _CHIPSET_GEN[_n] = _gen

_CHIPSET_RE = re.compile(r"\b([ABHXZ]\d{3}E?)(?=[A-Z0-9-]*\b)", re.IGNORECASE)

# CPU family -> chipset generation -> support. "bios" means support depends on
# the board's BIOS version, so it needs verification unless the board has
# bios_verified=True.
CPU_BOARD_SUPPORT = {
    "ryzen_1000": {"am4_300": "native", "am4_400": "native", "am4_500": "unsupported"},
    "ryzen_2000": {"am4_300": "bios", "am4_400": "native", "am4_500": "unsupported"},
    "ryzen_3000": {"am4_300": "bios", "am4_400": "bios", "am4_500": "native"},
    "ryzen_4000": {"am4_300": "unsupported", "am4_400": "bios", "am4_500": "native"},
    "ryzen_5000": {"am4_300": "bios", "am4_400": "bios", "am4_500": "bios"},
    "ryzen_7000": {"am5_600": "native", "am5_800": "native"},
    "ryzen_8000": {"am5_600": "bios", "am5_800": "native"},
    "ryzen_9000": {"am5_600": "bios", "am5_800": "native"},
    "intel_8": {"intel_300": "native"},
    "intel_9": {"intel_300": "bios"},
    "intel_10": {"intel_400": "native", "intel_500": "native"},
    "intel_11": {"intel_400": "bios", "intel_500": "native"},
    "intel_12": {"intel_600": "native", "intel_700": "native"},
    "intel_13": {"intel_600": "bios", "intel_700": "native"},
    "intel_14": {"intel_600": "bios", "intel_700": "native"},
    "intel_ultra2": {"intel_800": "native"},
}
# Chipset-level exceptions to the table above.
_CHIPSET_EXCEPTIONS = {("intel_11", "H410"): "unsupported", ("intel_11", "B460"): "unsupported"}

# Conservative capacity every board of a platform is known to accept.
_PLATFORM_SAFE_MEMORY_GB = {"AM4": 64, "AM5": 128, "LGA1700": 128, "LGA1851": 128, "LGA1200": 64, "LGA1151-v2": 64}
# Chipsets where some boards ship without an M.2 slot.
_M2_UNCERTAIN_CHIPSETS = {"A320", "H310", "H410", "H510"}


def parse_chipset(text):
    """Return the known chipset name (e.g. 'B550', 'X670E') found in text, or ''."""
    for m in _CHIPSET_RE.finditer(str(text or "")):
        name = m.group(1).upper()
        if name in _CHIPSET_GEN:
            return name
        if name.endswith("E") and name[:-1] in _CHIPSET_GEN:
            return name[:-1]
    return ""


def parse_cpu_family(text):
    """Return {'family', 'has_igpu'} for a CPU name, or {} when unknown."""
    s = str(text or "")
    m_ultra = _CORE_ULTRA_RE.search(s)
    if m_ultra:
        return {"family": "intel_ultra2", "has_igpu": (m_ultra.group(3) or "").upper() not in ("F", "KF")}
    m_intel = _INTEL_CORE_RE.search(s)
    if m_intel:
        gen = int(m_intel.group(2)) // 1000
        if int(m_intel.group(2)) >= 10000:
            gen = int(m_intel.group(2)) // 1000
        suffix = (m_intel.group(3) or "").upper()
        return {"family": f"intel_{gen}", "has_igpu": suffix not in ("F", "KF")}
    if re.search(r"\bryzen\b", s, re.I):
        cleaned = re.sub(r"\b(?:rtx|gtx|gt|rx)\s*-?\s*\d{3,4}\b", " ", s, flags=re.I)
        for m in _RYZEN_RE.finditer(cleaned):
            num = int(m.group(1))
            series = num // 1000
            suffix = (m.group(2) or "").upper()
            if series not in (1, 2, 3, 4, 5, 7, 8, 9):
                continue
            if series in (7, 8, 9):
                has_igpu = suffix != "F"
            else:
                has_igpu = suffix in ("G", "GE")
            return {"family": f"ryzen_{series}000", "has_igpu": has_igpu}
    return {}


def _as_int(v):
    try:
        if v is None or v == "":
            return None
        return int(v)
    except (TypeError, ValueError):
        return None


def _connectors(raw):
    """Normalize a connector spec into {'pcie_8pin': n, 'pcie_6pin': n, '12vhpwr': n} or None."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, dict):
        out = {}
        for k in ("pcie_8pin", "pcie_6pin", "12vhpwr"):
            n = _as_int(raw.get(k))
            if n:
                out[k] = n
        return out
    text = str(raw).lower()
    out = {}
    for key, pat in (("12vhpwr", r"(\d+)?\s*x?\s*(?:12vhpwr|12v-2x6|16[\s-]?pin)"),
                     ("pcie_8pin", r"(\d+)?\s*x?\s*8[\s-]?pin"),
                     ("pcie_6pin", r"(\d+)?\s*x?\s*6[\s-]?pin")):
        m = re.search(pat, text)
        if m:
            out[key] = int(m.group(1) or 1)
    if not out and re.search(r"\bnone\b|bus[\s-]?powered", text):
        return {}
    return out or None


def part_specs(category, part):
    """
    Normalize a part into the spec dict check_build uses.

    `part` may be a string (name only) or a dict with "name" and optional
    evidence in part["specs"] or at the top level (see SPEC_KEYS). Inventory
    fields platform, ram_type, capacity_gb and quantity are understood too.
    """
    if isinstance(part, str):
        part = {"name": part}
    part = part or {}
    name = str(part.get("name") or part.get("model") or "")
    given = {}
    for k in SPEC_KEYS:
        if part.get(k) not in (None, ""):
            given[k] = part[k]
    given.update({k: v for k, v in (part.get("specs") or {}).items() if k in SPEC_KEYS and v not in (None, "")})
    spec = {"category": category, "name": name}
    up = name.upper()

    if category == "cpu":
        fam = parse_cpu_family(name)
        cpu = parse_cpu_specs(name, category="cpu")
        spec["family"] = fam.get("family", "")
        spec["has_igpu"] = given.get("has_igpu", fam.get("has_igpu"))
        spec["platform"] = str(given.get("platform") or part.get("platform") or cpu.get("platform") or "").upper()
        spec["ddr"] = str(given.get("ddr") or cpu.get("ddr") or "").upper()
    elif category == "mobo":
        mb = parse_mobo_specs(name)
        chipset = str(given.get("chipset") or parse_chipset(name)).upper()
        spec["chipset"] = chipset
        spec["chipset_gen"] = _CHIPSET_GEN.get(chipset, "")
        spec["platform"] = str(given.get("platform") or part.get("platform") or mb.get("platform") or "").upper()
        spec["ddr"] = str(given.get("ddr") or part.get("ram_type") or mb.get("ddr") or "").upper()
        spec["form_factor"] = str(given.get("form_factor") or mb.get("form_factor") or "")
        slots = _as_int(given.get("memory_slots"))
        if slots is None and spec["form_factor"] == "ITX":
            slots = 2
        spec["memory_slots"] = slots
        spec["max_memory_gb"] = _as_int(given.get("max_memory_gb"))
        spec["m2_slots"] = _as_int(given.get("m2_slots"))
        spec["bios_verified"] = given.get("bios_verified") is True
        spec["bios_version"] = str(given.get("bios_version") or "")
    elif category == "ram":
        ram = parse_ram_specs(name, category="ram")
        spec["ddr"] = str(given.get("ddr") or part.get("ram_type") or ram.get("ddr") or "").upper()
        sticks = _as_int(given.get("sticks"))
        if sticks is None:
            sticks = _as_int(part.get("quantity")) if part.get("capacity_gb") else None
        if sticks is None:
            sticks = ram.get("sticks") or None
        stick_gb = _as_int(given.get("stick_gb")) or _as_int(part.get("capacity_gb")) or ram.get("stick_gb") or None
        total = _as_int(given.get("ram_gb"))
        if total is None and sticks and stick_gb:
            total = sticks * stick_gb
        if total is None:
            total = ram.get("ram_gb") or None
        spec.update({"sticks": sticks, "stick_gb": stick_gb, "ram_gb": total})
        form = str(given.get("module_form") or "").lower()
        if not form:
            from data.sold_parser import LAPTOP_RAM as _LAPTOP_RAM_RE
            form = "sodimm" if _LAPTOP_RAM_RE.search(name) else "desktop"
        spec["module_form"] = form
        spec["registered"] = bool(given.get("registered")) or bool(re.search(r"\b(?:rdimm|registered|lrdimm|server)\b", name, re.I))
        spec["ecc"] = bool(given.get("ecc")) or bool(re.search(r"\becc\b", name, re.I))
    elif category == "gpu":
        g = parse_gpu_specs(name)
        spec["gpu_model"] = g.get("gpu_model", "")
        spec["min_psu_w"] = g.get("min_psu_w") or 0
        spec["power_connectors"] = _connectors(given.get("power_connectors"))
        spec["length_mm"] = _as_int(given.get("length_mm"))
    elif category == "psu":
        watts = _as_int(given.get("psu_w")) or parse_psu_wattage(name)
        spec["psu_w"] = watts
        spec["connectors"] = _connectors(given.get("connectors"))
        ff = str(given.get("psu_form_factor") or given.get("form_factor") or "")
        if not ff:
            ff = "SFX" if re.search(r"\bSFX(?:-L)?\b", up) else ("ATX" if re.search(r"\bATX\b", up) else "")
        spec["psu_form_factor"] = ff.upper()
    elif category == "case":
        supports = given.get("supports_form_factors")
        if isinstance(supports, str):
            supports = [s.strip() for s in supports.split(",") if s.strip()]
        if not supports:
            if re.search(r"\be[\s-]?atx\b", name, re.I):
                supports = ["EATX", "ATX", "mATX", "ITX"]
            elif re.search(r"\b(?:micro[\s-]?atx|m[\s-]?atx)\b", name, re.I):
                supports = ["mATX", "ITX"]
            elif re.search(r"\b(?:mini[\s-]?itx|itx)\b", name, re.I):
                supports = ["ITX"]
            elif re.search(r"\b(?:atx|mid[\s-]?tower|full[\s-]?tower)\b", name, re.I):
                supports = ["ATX", "mATX", "ITX"]
            else:
                supports = []
        spec["supports_form_factors"] = list(supports)
        spec["max_gpu_length_mm"] = _as_int(given.get("max_gpu_length_mm"))
        spec["max_cooler_height_mm"] = _as_int(given.get("max_cooler_height_mm"))
        rad = given.get("radiator_support_mm")
        spec["radiator_support_mm"] = [int(x) for x in rad] if isinstance(rad, (list, tuple)) else []
        spec["psu_form_factor"] = str(given.get("psu_form_factor") or "").upper()
    elif category == "cooler":
        sockets = given.get("sockets")
        if isinstance(sockets, str):
            sockets = [s.strip() for s in sockets.split(",") if s.strip()]
        if not sockets:
            sockets = sorted({m.upper().replace(" ", "") for m in re.findall(r"\b(?:AM[45]|LGA\s?1[0-9]{3})\b", name, re.I)})
        spec["sockets"] = [s.upper().replace(" ", "") for s in sockets]
        spec["height_mm"] = _as_int(given.get("height_mm"))
        spec["radiator_mm"] = _as_int(given.get("radiator_mm"))
        if spec["radiator_mm"] is None:
            m_rad = re.search(r"\b(120|140|240|280|360|420)\s*mm\b", name, re.I)
            if m_rad and re.search(r"\b(?:aio|liquid|radiator)\b", name, re.I):
                spec["radiator_mm"] = int(m_rad.group(1))
    elif category == "storage":
        iface = str(given.get("interface") or "").lower()
        if not iface:
            if re.search(r"\bnvme\b|\bm\.?2\b|\bpcie\b", name, re.I):
                iface = "nvme"
            elif re.search(r"\bsata\b|\b2\.5\"?\b|\bhdd\b", name, re.I):
                iface = "sata"
        spec["interface"] = iface
    return spec


def _check(constraint, status, reason, parts):
    return {"constraint": constraint, "status": status, "reason": reason, "parts": list(parts)}


def _cpu_board(cpu, mobo):
    parts = ("cpu", "mobo")
    if cpu["platform"] and mobo["platform"] and cpu["platform"] != mobo["platform"]:
        return _check("cpu_board", CONFLICT, f"Socket mismatch: {cpu['name']} is {cpu['platform']}, {mobo['name']} is {mobo['platform']}.", parts)
    if not cpu["platform"] or not mobo["platform"]:
        return _check("cpu_board", NEEDS_VERIFICATION, "CPU or board socket is unknown.", parts)
    if not cpu["family"] or not mobo["chipset_gen"]:
        return _check("cpu_board", NEEDS_VERIFICATION, f"Same socket ({cpu['platform']}), but the CPU generation or board chipset is unknown. Check the board's CPU support list.", parts)
    support = _CHIPSET_EXCEPTIONS.get((cpu["family"], mobo["chipset"])) or CPU_BOARD_SUPPORT.get(cpu["family"], {}).get(mobo["chipset_gen"])
    if support == "unsupported":
        return _check("cpu_board", CONFLICT, f"{mobo['chipset']} boards do not support {cpu['name']}.", parts)
    if support == "native":
        return _check("cpu_board", FITS, f"{mobo['chipset']} supports {cpu['name']} on its launch BIOS.", parts)
    if support == "bios":
        if mobo["bios_verified"]:
            ver = f" (BIOS {mobo['bios_version']})" if mobo["bios_version"] else ""
            return _check("cpu_board", FITS, f"Board BIOS confirmed to support {cpu['name']}{ver}.", parts)
        return _check("cpu_board", NEEDS_VERIFICATION, f"{cpu['name']} needs a BIOS update on {mobo['chipset']} boards. Confirm the BIOS version or a CPU-less flashback path.", parts)
    return _check("cpu_board", NEEDS_VERIFICATION, f"No support data for {cpu['name']} on {mobo['chipset']}. Check the board's CPU support list.", parts)


def _memory(ram, mobo, cpu):
    checks = []
    board_ddr = (mobo or {}).get("ddr") or (cpu or {}).get("ddr") or ""
    against = "board" if mobo and mobo.get("ddr") else "CPU"
    parts = ("ram", "mobo") if mobo else ("ram", "cpu")
    ok = ddr_compatible(ram["ddr"], board_ddr)
    if ok is False:
        checks.append(_check("memory_ddr", CONFLICT, f"{ram['ddr']} RAM does not fit a {board_ddr} {against}.", parts))
    elif ok is True:
        checks.append(_check("memory_ddr", FITS, f"{ram['ddr']} matches the {against}.", parts))
    elif not ram["ddr"] or not board_ddr:
        checks.append(_check("memory_ddr", NEEDS_VERIFICATION, "RAM or board DDR generation is unknown.", parts))
    else:
        checks.append(_check("memory_ddr", NEEDS_VERIFICATION, f"Board supports {board_ddr}. Confirm whether this exact board is DDR4 or DDR5.", parts))

    if ram["module_form"] != "desktop":
        checks.append(_check("memory_form", CONFLICT, "Laptop SO-DIMM modules do not fit desktop boards.", ("ram",)))
    elif ram["registered"]:
        checks.append(_check("memory_form", CONFLICT, "Registered/server memory does not work on consumer desktop boards.", ("ram",)))
    elif ram["ecc"]:
        checks.append(_check("memory_form", NEEDS_VERIFICATION, "Unbuffered ECC works only on some boards. Confirm support.", ("ram",)))
    else:
        checks.append(_check("memory_form", FITS, "Desktop DIMM.", ("ram",)))

    if mobo:
        slots = mobo.get("memory_slots")
        sticks = ram.get("sticks")
        if not sticks:
            checks.append(_check("memory_slots", NEEDS_VERIFICATION, "Module count is unknown.", ("ram", "mobo")))
        elif slots is not None and sticks > slots:
            checks.append(_check("memory_slots", CONFLICT, f"{sticks} modules exceed the board's {slots} slots.", ("ram", "mobo")))
        elif slots is not None or sticks <= 2:
            checks.append(_check("memory_slots", FITS, f"{sticks} module(s) fit the board's slots.", ("ram", "mobo")))
        else:
            checks.append(_check("memory_slots", NEEDS_VERIFICATION, f"{sticks} modules need a 4-slot board. Slot count is unknown.", ("ram", "mobo")))

        total = ram.get("ram_gb")
        limit = mobo.get("max_memory_gb")
        if not total:
            checks.append(_check("memory_capacity", NEEDS_VERIFICATION, "Total RAM capacity is unknown.", ("ram", "mobo")))
        elif limit is not None:
            status = FITS if total <= limit else CONFLICT
            checks.append(_check("memory_capacity", status, f"{total}GB against a {limit}GB board limit.", ("ram", "mobo")))
        else:
            safe = _PLATFORM_SAFE_MEMORY_GB.get(mobo.get("platform") or "")
            if safe and total <= safe:
                checks.append(_check("memory_capacity", FITS, f"{total}GB is within every {mobo['platform']} board's limit.", ("ram", "mobo")))
            else:
                checks.append(_check("memory_capacity", NEEDS_VERIFICATION, f"Confirm the board accepts {total}GB.", ("ram", "mobo")))
    return checks


def _gpu_power(gpu, psu):
    checks = []
    need = gpu.get("min_psu_w") or 0
    watts = psu.get("psu_w")
    if not need:
        checks.append(_check("psu_capacity", NEEDS_VERIFICATION, "GPU model unknown, so the PSU requirement is unknown.", ("gpu", "psu")))
    elif not watts:
        checks.append(_check("psu_capacity", NEEDS_VERIFICATION, f"PSU wattage unknown. {gpu['gpu_model']} needs {need}W.", ("gpu", "psu")))
    elif watts < need:
        checks.append(_check("psu_capacity", CONFLICT, f"{watts}W PSU is below the {need}W {gpu['gpu_model']} recommendation.", ("gpu", "psu")))
    else:
        checks.append(_check("psu_capacity", FITS, f"{watts}W PSU meets the {need}W recommendation.", ("gpu", "psu")))

    g_conn = gpu.get("power_connectors")
    p_conn = psu.get("connectors")
    if g_conn is None or p_conn is None:
        checks.append(_check("psu_connectors", NEEDS_VERIFICATION, "Confirm the PSU has the GPU's power connectors.", ("gpu", "psu")))
    else:
        short = []
        need_12v = g_conn.get("12vhpwr", 0)
        have_12v = p_conn.get("12vhpwr", 0)
        spare_8 = p_conn.get("pcie_8pin", 0)
        if need_12v > have_12v:
            # A 12VHPWR adapter typically consumes three 8-pin leads.
            adapt = (need_12v - have_12v) * 3
            if spare_8 >= adapt:
                spare_8 -= adapt
            else:
                short.append("12VHPWR")
        if g_conn.get("pcie_8pin", 0) > spare_8:
            short.append(f"{g_conn['pcie_8pin']}x 8-pin")
        else:
            spare_8 -= g_conn.get("pcie_8pin", 0)
        if g_conn.get("pcie_6pin", 0) > spare_8 + p_conn.get("pcie_6pin", 0):
            short.append(f"{g_conn['pcie_6pin']}x 6-pin")
        if short:
            checks.append(_check("psu_connectors", CONFLICT, f"PSU lacks {', '.join(short)} for the GPU.", ("gpu", "psu")))
        else:
            checks.append(_check("psu_connectors", FITS, "PSU has the GPU's power connectors.", ("gpu", "psu")))
    return checks


def _enclosure(specs):
    checks = []
    case = specs.get("case")
    mobo = specs.get("mobo")
    psu = specs.get("psu")
    gpu = specs.get("gpu")
    cooler = specs.get("cooler")
    if case and mobo:
        ff = mobo.get("form_factor")
        sup = case.get("supports_form_factors") or []
        if not ff or not sup:
            checks.append(_check("case_board", NEEDS_VERIFICATION, "Board or case form factor is unknown.", ("case", "mobo")))
        elif ff in sup:
            checks.append(_check("case_board", FITS, f"{ff} board fits the case.", ("case", "mobo")))
        else:
            checks.append(_check("case_board", CONFLICT, f"{ff} board does not fit a case for {'/'.join(sup)}.", ("case", "mobo")))
    if case and psu:
        c_ff = case.get("psu_form_factor")
        p_ff = psu.get("psu_form_factor")
        sup = case.get("supports_form_factors") or []
        if c_ff and p_ff:
            ok = p_ff == c_ff or (c_ff == "ATX" and p_ff == "SFX")
            checks.append(_check("case_psu", FITS if ok else CONFLICT, f"{p_ff} PSU in a case for {c_ff} PSUs.", ("case", "psu")))
        elif "ATX" in sup and p_ff in ("", "ATX"):
            checks.append(_check("case_psu", FITS, "ATX cases take ATX power supplies.", ("case", "psu")))
        else:
            checks.append(_check("case_psu", NEEDS_VERIFICATION, "Confirm the case accepts this PSU form factor.", ("case", "psu")))
    if case and gpu:
        g_len = gpu.get("length_mm")
        c_max = case.get("max_gpu_length_mm")
        if g_len and c_max:
            status = FITS if g_len <= c_max else CONFLICT
            checks.append(_check("gpu_clearance", status, f"{g_len}mm card against {c_max}mm clearance.", ("case", "gpu")))
        else:
            checks.append(_check("gpu_clearance", NEEDS_VERIFICATION, "Card length or case GPU clearance is unknown.", ("case", "gpu")))
    if cooler:
        cpu_plat = (specs.get("cpu") or {}).get("platform") or (mobo or {}).get("platform") or ""
        sockets = cooler.get("sockets") or []
        if not cpu_plat or not sockets:
            checks.append(_check("cooler_mount", NEEDS_VERIFICATION, "Cooler socket support or CPU socket is unknown.", ("cooler",)))
        elif cpu_plat in sockets:
            checks.append(_check("cooler_mount", FITS, f"Cooler mounts on {cpu_plat}.", ("cooler",)))
        else:
            checks.append(_check("cooler_mount", CONFLICT, f"Cooler supports {', '.join(sockets)}, not {cpu_plat}.", ("cooler",)))
        if case:
            rad = cooler.get("radiator_mm")
            if rad:
                sup = case.get("radiator_support_mm") or []
                if not sup:
                    checks.append(_check("radiator_fit", NEEDS_VERIFICATION, f"Confirm the case takes a {rad}mm radiator.", ("cooler", "case")))
                else:
                    status = FITS if rad in sup else CONFLICT
                    checks.append(_check("radiator_fit", status, f"{rad}mm radiator, case supports {sup}.", ("cooler", "case")))
            else:
                h = cooler.get("height_mm")
                c_max = case.get("max_cooler_height_mm")
                if h and c_max:
                    status = FITS if h <= c_max else CONFLICT
                    checks.append(_check("cooler_clearance", status, f"{h}mm cooler against {c_max}mm clearance.", ("cooler", "case")))
                else:
                    checks.append(_check("cooler_clearance", NEEDS_VERIFICATION, "Cooler height or case clearance is unknown.", ("cooler", "case")))
    return checks


def _storage_and_display(specs, gpu_required=True):
    checks = []
    storage = specs.get("storage")
    mobo = specs.get("mobo")
    if storage and mobo:
        iface = storage.get("interface")
        if iface == "sata":
            checks.append(_check("storage_interface", FITS, "Desktop boards have SATA ports.", ("storage", "mobo")))
        elif iface == "nvme":
            m2 = mobo.get("m2_slots")
            if m2 is not None:
                status = FITS if m2 > 0 else CONFLICT
                checks.append(_check("storage_interface", status, f"Board has {m2} M.2 slot(s).", ("storage", "mobo")))
            elif mobo.get("chipset") and mobo["chipset"] not in _M2_UNCERTAIN_CHIPSETS:
                checks.append(_check("storage_interface", FITS, f"{mobo['chipset']} boards include an M.2 slot.", ("storage", "mobo")))
            else:
                checks.append(_check("storage_interface", NEEDS_VERIFICATION, "Confirm the board has an M.2 NVMe slot.", ("storage", "mobo")))
        else:
            checks.append(_check("storage_interface", NEEDS_VERIFICATION, "Drive interface is unknown.", ("storage", "mobo")))
    cpu = specs.get("cpu")
    if specs.get("gpu"):
        checks.append(_check("display_output", FITS, "Discrete GPU provides display output.", ("gpu",)))
    elif cpu and not gpu_required:
        # When a GPU is required, its absence is reported in "missing", not here.
        igpu = cpu.get("has_igpu")
        if igpu is True:
            checks.append(_check("display_output", FITS, "CPU has integrated graphics.", ("cpu",)))
        elif igpu is False:
            checks.append(_check("display_output", CONFLICT, f"{cpu['name']} has no integrated graphics and the build has no GPU.", ("cpu",)))
        else:
            checks.append(_check("display_output", NEEDS_VERIFICATION, "Confirm the CPU has integrated graphics.", ("cpu",)))
    return checks


def check_build(parts, required=BUILD_CATEGORIES):
    """
    Evaluate every constraint between the parts present.

    parts: {category: part} where part is a name string or a dict (see part_specs).
    required: categories a complete build needs. Absent ones are listed in
      "missing" and keep "complete" False; they never count as conflicts.

    Returns {
      "status": "fits" | "conflict" | "needs_verification",  # worst check
      "verified": bool,   # complete and every check fits
      "complete": bool,
      "missing": [category, ...],
      "checks": [{"constraint", "status", "reason", "parts"}],
      "conflicts": [reason, ...],
      "needs_verification": [reason, ...],
    }
    A partial set of parts gives the early-pruning result for those parts only.
    """
    specs = {}
    for cat, part in (parts or {}).items():
        if cat in BUILD_CATEGORIES and part:
            specs[cat] = part_specs(cat, part)
    checks = []
    if "cpu" in specs and "mobo" in specs:
        checks.append(_cpu_board(specs["cpu"], specs["mobo"]))
    if "ram" in specs and ("mobo" in specs or "cpu" in specs):
        checks.extend(_memory(specs["ram"], specs.get("mobo"), specs.get("cpu")))
    if "gpu" in specs and "psu" in specs:
        checks.extend(_gpu_power(specs["gpu"], specs["psu"]))
    checks.extend(_enclosure(specs))
    checks.extend(_storage_and_display(specs, gpu_required="gpu" in (required or ())))

    missing = [c for c in required if c not in specs]
    conflicts = [c["reason"] for c in checks if c["status"] == CONFLICT]
    unknown = [c["reason"] for c in checks if c["status"] == NEEDS_VERIFICATION]
    status = CONFLICT if conflicts else (NEEDS_VERIFICATION if unknown else FITS)
    return {
        "status": status,
        "verified": status == FITS and not missing,
        "complete": not missing,
        "missing": missing,
        "checks": checks,
        "conflicts": conflicts,
        "needs_verification": unknown,
    }
