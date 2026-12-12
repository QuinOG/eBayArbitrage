"""
Finds the parts in a listing (title first, then item specifics and description), prices them,
and works out the profit.

    parts_value = value of every part found (CPU, board, RAM, GPU)
    cost        = price + shipping + sales tax
    profit      = parts_value - cost

Run `python scanner.py` to scan eBay and print the deals in the terminal.
"""

import re

import config
from prices import PRICES, lookup
from data.sold_parser import (CHIPSET, DESKTOP_FORM_CONFIRM, DESKTOP_GAMING_RAM, LAPTOP_RAM, MODEL_PATTERNS,
                              MOBO_JUNK, OEM_BARE_RAM, OEM_OR_LAPTOP, SERVER_RAM_PART_NUMBERS, SERVER_RAM_STRICT,
                              SODIMM_PART_NUMBERS, SODIMM_STRICT, extract_gpu, extract_mobo, extract_ram)

PART_NAMES = {"cpu": "CPU", "mobo": "Motherboard", "ram": "RAM", "gpu": "GPU"}

# Used by the "Evaluate a listing" page: look for every part, expect a CPU, board and RAM.
MANUAL_SEARCH = {"name": "Manual", "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo", "ram"]}


# --- What kind of listing it is ---

# "Lot of 3", "(LOT OF 3)", "5 pcs": several of the same item
LOT = re.compile(r"\blot\s*(?:of\s*)?(\d+)\b|\b(\d+)\s*(?:pcs|pieces)\b|\bx\s?([2-9])\b(?!\s*(?:fans?|gb|tb|mb|monitors?|displays?)\b)",
                 re.IGNORECASE)
# An empty box, a cooler or a bracket listed under a part's name. These are valued at $0, or
# "EMPTY BOX - RTX 5080" would be scored as a $1,800 card.
ACCESSORY = re.compile(
    r"\bempty\s+box\b|\b(?:retail\s+)?box\s+only\b|"
    r"\b(?:fans?|coolers?|heat\s*sinks?|shroud|backplate|bracket|shield|manual|cables?|box)\s+only\b|"
    # "GPU Fans for EVGA RTX 2060", "Water block for RTX 3080": an accessory for the part
    r"\b(?:fans?|heat\s*sinks?|shroud|backplate|water\s*block|waterblock|bracket|riser|thermal\s*pads?)\s+"
    r"(?:for|fits|compatible)\b|\breplacement\s+(?:fans?|coolers?|shroud)\b|"
    # "Wraith Prism Cooler for Ryzen 7", but not "Ryzen 7 5800X with cooler for sale"
    r"^\D{0,50}?\bcoolers?\s+(?:for|fits|compatible)\b|"
    # "i9-13900K Contact Frame for LGA1700", but "i9-9900K delidded" or "with contact frame" is still a CPU
    r"\b(?:contact\s*frame|socket\s*(?:cover|protector)s?|mount(?:ing)?\s*kit)\s+(?:for|fits|compatible)\b|"
    r"\bdelid\s*(?:tool|kit)s?\b|"
    r"\b(?:support|sag|anti[- ]sag)\s+(?:bracket|brace|stand)\b|\bdummy\b|\bdisplay\s+model\b", re.IGNORECASE)
# A combo or bundle listed in a single-part category, like a CPU with a board in the CPU category.
BUNDLE = re.compile(r"\b(?:combo|bundle)\b|(?:w/|with|\+|&|\band\b)\s*(?:an?\s+)?(?:\w+\s+){0,2}(?:motherboard|mobo)\b",
                    re.IGNORECASE)
# "NO RAM", "w/o GPU", "without CPU": parts the title says aren't included
TITLE_NO = re.compile(r"\b(?:no|w/o|without|minus)\s+(?:the\s+)?(cpu|processor|ram|memory|gpu|graphics\s*card|"
                      r"video\s*card|motherboard|mobo)\b(?!\s*(?:cooler|fan|heatsink|heat sink))",
                      re.IGNORECASE)  # "no CPU cooler" is about the cooler
TITLE_NO_PART = {"cpu": "cpu", "processor": "cpu", "ram": "ram", "memory": "ram", "gpu": "gpu", "graphics": "gpu",
                 "video": "gpu", "motherboard": "mobo", "mobo": "mobo"}
# Prebuilt PCs from big brands use their own boards, which aren't sold or priced on their own.
PREBUILT = re.compile(OEM_OR_LAPTOP.pattern + r"|apple|imac|mac\s*mini|alienware|raspberry|mini\s*pc|\btiny\b|"
                      r"\bnuc\b|thin\s*client|all[- ]in[- ]one|beelink|minisforum|gmktec|geekom|zbox", re.IGNORECASE)
# Small PCs and laptops take laptop-size RAM (SODIMM).
SMALL_PC = re.compile(r"\bmini\b(?![\s-]*(?:itx|tower|atx))|\btiny\b|\bmicro\b(?![\s-]*atx)|\busff\b|\bmff\b|\bnuc\b|"
                      r"all[- ]in[- ]one|\bimac\b|mac\s*mini|laptop|notebook|chromebox|thin\s*client", re.IGNORECASE)
MOBILE_CPU = re.compile(r"\d(?:U|H|HQ|HS|HX|Y)$")  # "Core i5-8265U", "Ryzen 5 5600H"


# --- Cleaning text before the sold_parser.py extractors read it ---

# Desktop titles mix many parts, which confuses the RAM and board extractors.
# These remove text that belongs to other parts before we look for RAM or a board.
GPU_MEMORY = re.compile(r"(\b(?:rtx|gtx|gt|rx|arc|quadro)\s*-?\s*[a-z]?\d{3,4}(?:\s*(?:ti|super|xtx|xt|gre))*)"
                        r"\s*(?:\d|1[0-2]|16|20|24|32(?=\s*gb\s*gddr))\s*gb\b(?!\s*(?:ddr[345]|ram|memory|sodimm|dimm)\b)", re.IGNORECASE)
BANDWIDTH = re.compile(r"\b\d+(?:\.\d+)?\s*gb(?:it)?\s*(?:/\s*s(?:ec)?\b|ps\b)", re.IGNORECASE)
# "8GB nVIDIA RTX 3070": the GPU's memory written before its name
GPU_MEMORY_BEFORE = re.compile(r"\b\d{1,2}\s*gb\s+(?=(?:(?:nvidia|amd|geforce|radeon)\s+)*(?:rtx|gtx|gt|rx|arc)\b)",
                               re.IGNORECASE)
LISTING_WORDS = re.compile(r"\b(?:combo|bundle|kit|set|package|deal)\b", re.IGNORECASE)
STORAGE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:tb|gb)(?:\s*(?:nvme|ssd|hdd|m\.2|sata))+\b|\b\d+(?:\.\d+)?\s*tb\b",
                     re.IGNORECASE)
# "8GB GPU", "12GB GDDR6", "1TB of storage": sizes that belong to another part.
OTHER_SIZES = re.compile(r"\b\d+(?:\.\d+)?\s*(?:gb|tb)\s+(?:of\s+)?(?:gpu|graphics|video|vram|gddr\d\w*|"
                         r"storage|ssd|hdd|nvme|m\.2|hard drive|drive)\b", re.IGNORECASE)
GPU_NAME = re.compile(r"\b(?:rtx|gtx|gt|rx)\s*-?\s*\d{3,4}(?:\s*(?:ti|super|xtx|xt|gre))*\b", re.IGNORECASE)
PART_WORDS = re.compile(r"\b(?:cpu|gpu|ram|mb|memory|processor|parts?|graphics|\d+\s*gb)\b", re.IGNORECASE)
CPU_NAME = re.compile(r"\bryzen\s*[3579]?\s*(?:pro\s*)?\d{4}\w*|\bi[3579][\s-]?\d{3,5}[a-z]{0,3}\b|"
                      r"\bcore\s*ultra\s*[579]\s*\d{3}\w*", re.IGNORECASE)

# "Ryzen 2700X": the tier (3, 5, 7, 9) follows from the model number's second digit.
# "Ryzen 7000" (a series, second digit 0) is left alone.
RYZEN_NO_TIER = re.compile(r"\bryzen\s*(?=(\d)([1-9])\d{2}(?:x3d|xt|x|g|ge|f)?\b)", re.IGNORECASE)
RYZEN_TIER = {"1": "3", "2": "3", "3": "3", "4": "5", "5": "5", "6": "5", "7": "7", "8": "7", "9": "9"}
# "Ryzen 9 5000 Series": a CPU family, not a model
CPU_SERIES = re.compile(r"\d000$")
# "1070 Ti 8gb", "2060 graphics": an NVIDIA card named without RTX/GTX
BARE_GPU = re.compile(r"(?<![\w-])(?<!i[3579]\s)(?<!tx\s)((?:10[5-8]0|16[56]0|20[6-8]0|30[5-9]0|40[6-9]0|50[6-9]0)"
                      r"(?:\s*(?:ti|super))*)(?=\s*(?:\d{1,2}\s*gb|gpu|graphics|video))", re.IGNORECASE)
# Older Radeon cards extract_gpu doesn't know. There's no price data for them, but naming them
# shows "no price data, type a value" instead of "not identified".
OLD_RADEON = re.compile(r"\b(?:(r[579])\s*-?\s*(\d{3})(x?)|hd\s*-?\s*(\d{4}))\b", re.IGNORECASE)

# RAM kit layouts, rewritten the way extract_ram reads them ("2x8GB").
NUMBER_WORDS = re.compile(r"\b(two|three|four|six|eight)\b(?=\s*(?:\(?\d+\s*gb|x\b|sticks?|modules?|dimms?))", re.I)
NUMBERS = {"two": "2", "three": "3", "four": "4", "six": "6", "eight": "8"}
# "6 identical modules of 2GB", "2 sticks 8gb", "4 x DIMMs @ 8GB"
STICKS_OF = re.compile(r"\b([1-8])\s*(?:x\s*)?(?:(?:identical|matching|ram|memory)\s+)?(?:modules?|sticks?|dimms?|pieces|pcs)\s*(?:of\s*|x\s*|@\s*)?(\d{1,3})\s*gb\b",
                       re.IGNORECASE)
# "(2) 8GB", "2 8GB sticks"
COUNT_SIZE = re.compile(r"(?:\(([1-8])\)\s*x?\s*(\d{1,3})\s*gb\b|\b([1-8])\s+(\d{1,3})\s*gb(?=\s*(?:ddr\d\s*)?(?:sticks?|modules?|dimms?)\b))",
                        re.IGNORECASE)
# "16GB (2 sticks)", "32GB 4 dimms"
SIZE_IN = re.compile(r"\b(\d{1,3})\s*gb\s*(ddr\d\s*)?\(?\s*([1-8])\s*(?:x\s*)?(?:sticks?|modules?|dimms?)\)?", re.IGNORECASE)
# The kit layout is written as one stick: "1x16GB", "16GB x1", "single stick"
ONE_STICK = re.compile(r"\b1\s*x\s*\d+\s*gb|\d+\s*gb\s*x\s*1\b|single\s*(?:stick|module|dimm|channel)", re.IGNORECASE)
NO_HEATSINK_RAM = re.compile(
    r"does\s+not\s+include\s+a\s+heat\s*sink|\bno\s+heat\s*(?:sink|spreader)s?\b|"
    r"\bwithout\s+(?:a\s+)?heat\s*(?:sink|spreader)s?\b|\bbare\s+pcb\b|\bgreen\s+pcb\b",
    re.IGNORECASE,
)


def split_size(m):
    total, ddr, n = int(m[1]), m[2] or "", int(m[3])
    return f"{total}GB {ddr}({n}x{total // n}GB)" if total % n == 0 and n > 1 else m[0]


def normalize_ram_layout(text):
    """ "6 modules of 2GB" -> "6x2GB", "16GB (2 sticks)" -> "16GB (2x8GB)" """
    text = NUMBER_WORDS.sub(lambda m: NUMBERS[m[1].lower()], text)
    text = re.sub(r"(?<=[\dbB])\s*\*\s*(?=\d)", "x", text)  # "8GB*2" -> "8GBx2"
    text = STICKS_OF.sub(lambda m: f"{m[1]}x{m[2]}GB", text)
    text = COUNT_SIZE.sub(lambda m: f"{m[1] or m[3]}x{m[2] or m[4]}GB", text)
    return SIZE_IN.sub(split_size, text)


def name_bare_gpu(m):
    return ("RTX " if int(m[1][:4]) >= 2000 else "GTX ") + m[1]


def clean_title(part, title):
    if part == "cpu":
        title = RYZEN_NO_TIER.sub(lambda m: f"Ryzen {RYZEN_TIER[m[2]]} ", title)  # "Ryzen 2700X" -> "Ryzen 7 2700X"
        title = re.sub(r"(\d{4})\s*[vV](\d)\b", r"\1 v\2", title)  # "E5-2660V2" -> "E5-2660 v2"
    if part in ("gpu", "ram", "mobo"):
        title = BARE_GPU.sub(name_bare_gpu, title)  # "1070 Ti 8gb" -> "GTX 1070 Ti 8gb"
    if part in ("ram", "mobo"):
        title = GPU_MEMORY.sub(r"\1", title)   # "RTX 3070 8GB" -> "RTX 3070"
        title = GPU_MEMORY_BEFORE.sub(" ", title)  # "8GB RTX 3070" -> "RTX 3070"
        title = STORAGE.sub(" ", title)        # "1TB", "512GB SSD" -> removed
        title = OTHER_SIZES.sub(" ", title)    # "8GB GPU", "12GB GDDR6" -> removed
    if part == "ram":
        title = BANDWIDTH.sub(" ", title)  # "32Gb/s M.2" is a speed, not 32GB of RAM
        title = re.sub(r"\blpddr\d\w*", " ", title, flags=re.IGNORECASE)  # soldered to the board, can't be resold
        title = re.sub(r"\b(pc[345]l?)\s+-\s*(?=\d)", r"\1-", title, flags=re.IGNORECASE)  # "PC3 - 10600" -> "PC3-10600"
        title = normalize_ram_layout(title)
    if part == "mobo":
        title = LISTING_WORDS.sub(" ", title)  # "B450M-A Combo" -> "B450M-A"
        # Other parts' names confuse the board name: "Ryzen 3 3100, Gigabyte B450M" was read as
        # "Gigabyte 3 3100 B450M", and "MSI GTX 970" as an MSI 970 board.
        # "Motherboard,Ryzen 9" and "Gaming+CPU" -> separate words
        title = re.sub(r"\+(?=[A-Za-z]{2})", " + ", title).replace(",", " , ")
        title = CPU_NAME.sub(" | ", GPU_NAME.sub(" | ", title))
        title = PART_WORDS.sub(" | ", title)  # "RAM 16GB, GPU. Gigabyte B450M" was read as "Gigabyte GPU B450M"
    return title


# --- RAM listed without its DDR type ---

# "16GB G.Skill Ripjaws" gets the type from its product line, its speed, or the rest of the
# listing (item specifics, board, CPU).
RAM_HINT = re.compile(r"\bram\b|memory|\bdimms?\b|\bsticks?\b|g\.?\s?skill|ripjaws?|trident|corsair|vengeance|"
                      r"dominator|kingston|hyperx|fury|crucial|ballistix|patriot|viper|t-?force|teamgroup|"
                      r"\badata\b|\bxpg\b|\bpny\b|\bxms\d?\b|sniper|aegis|\bflare\b", re.IGNORECASE)
NOT_RAM = re.compile(r"\bgddr|\bvram\b|\bgpu\b|graphics|video card|\bssd\b|\bnvme\b|\bhdd\b|storage|cache|lpddr",
                     re.IGNORECASE)
RAM_LINES = [
    ("DDR5", re.compile(r"ripjaws\s*[sm]5|trident\s*z5|flare\s*x5|fury\s*beast\s*ddr5|vengeance\s*(?:rgb\s*)?ddr5", re.I)),
    ("DDR4", re.compile(r"ripjaws\s*v\b|ripjaws\s*4|trident\s*z\b(?!5)|trident\s*z\s*(?:neo|rgb|royal)|"
                        r"vengeance\s*lpx|ballistix|flare\s*x\b|aegis|sniper\s*x|xpg\s*spectrix\s*d[456]0\b", re.I)),
    ("DDR3", re.compile(r"\bxms\s*3\b|ripjaws\s*x\b", re.I)),
]
DDR = re.compile(r"\bddr\s?[2345]|\bpc[2345]l?-", re.IGNORECASE)
EITHER = "DDR4|DDR5"  # boards and CPUs that came in both versions


def board_generation(model):
    """DDR type a board takes, from its chipset. EITHER for Intel 600 and 700 series, None if unknown."""
    upper = model.upper()
    if re.search(r"\bDDR4\b|\bD4\b", upper):
        return "DDR4"
    if re.search(r"\bDDR5\b|\bD5\b", upper):
        return "DDR5"
    for word in upper.replace("(", " ").replace("-", " ").split():
        m = CHIPSET.match(word.strip(",.;:"))
        if not m:
            continue
        chip = m.group(1)
        if re.match(r"A620|B650|X670|X870|B850|B840|Z890|B860|H810", chip):
            return "DDR5"
        if re.match(r"[HBZQ][67]\d0", chip):
            return EITHER  # Intel 600 and 700 series boards came in DDR4 and DDR5 versions
        if re.match(r"H61|H67|P67|Z68|B75|H77|Z77|Q77|H81|B85|H87|Z87|Q87|H97|Z97|X79|970|990", chip):
            return "DDR3"
        return "DDR4"  # Intel 100-500 series, X99, X299, AM4
    return None


def cpu_generation(model):
    """DDR type a CPU takes. EITHER for Intel 12th to 14th gen, None if unknown."""
    m = re.match(r"Ryzen \d (\d)\d{3}", model)
    if m:
        return "DDR5" if m[1] in "6789" else "DDR4"
    m = re.match(r"Core i\d-(\d+)\d{3}", model)
    if m:
        gen = int(m[1])
        return "DDR3" if 2 <= gen <= 4 else "DDR4" if 6 <= gen <= 11 else EITHER if 12 <= gen <= 14 else None
    if model.startswith("Core Ultra"):
        return "DDR5"
    return None


def ram_generation(listing, cpu=None, mobo=None):
    """(DDR type, where it came from) to assume for RAM listed without one, or (None, None)."""
    for line in listing.get("specifics") or []:
        m = re.match(r"memory type:\s*(ddr[345])", line, re.IGNORECASE)
        if m:
            return m[1].upper(), "the item specifics"
    board_gen = board_generation(mobo) if mobo else None
    cpu_gen = cpu_generation(cpu) if cpu else None
    if board_gen and not (board_gen == EITHER and cpu_gen and cpu_gen != EITHER):
        return board_gen, f"the board ({mobo})"
    if cpu_gen:
        return cpu_gen, f"the CPU ({cpu})"
    return None, None


def add_ram_generation(text, gen, loose=False):
    """
    Adds a DDR type to RAM text that has none: "16GB G.Skill Ripjaws" -> "16GB G.Skill Ripjaws DDR4".
    loose: the text is a PC's title, where a bare "16GB" is the RAM even without the word "RAM".
    """
    if DDR.search(text) or not re.search(r"\d\s*gb\b", text, re.IGNORECASE):
        return text
    if NOT_RAM.search(text) and not loose:
        return text
    if not (loose or RAM_HINT.search(text)):
        return text
    line_gen = next((g for g, pat in RAM_LINES if pat.search(text)), None)
    if line_gen or gen:
        return f"{text} {line_gen or gen}"
    speed = re.search(r"\b(\d{4})\s*(?:mhz|mt/?s)\b", text, re.IGNORECASE)
    if speed and 4800 <= int(speed[1]) <= 8400:
        return f"{text} DDR5"
    if speed and 2400 <= int(speed[1]) <= 4400:
        return f"{text} DDR4"
    return text


# --- Reading the item specifics and description ---

# A description line saying a part isn't included is skipped completely.
NOT_INCLUDED = re.compile(r"not included|n'?t (?:come|include)|does not (?:come|include)|without|sold separately|"
                          r"\bno (?:cpu|ram|gpu|memory|graphics|processor|cooler|psu)\b", re.IGNORECASE)

# Words in a TITLE that say one part isn't in the box. Checked per part, so "no RAM" still counts the CPU.
# "no CPU cooler" is about the cooler, so the CPU patterns refuse a following cooler/fan/heatsink.
NOT_A_COOLER = r"(?!\s*(?:cooler|fan|heatsink|heat sink))"
TITLE_EXCLUDES = {
    "cpu": re.compile(r"\bno (?:cpu|processor)\b" + NOT_A_COOLER + r"|\b(?:cpu|processor) not included\b|"
                      r"\bwithout (?:a |the )?(?:cpu|processor)\b" + NOT_A_COOLER + r"|"
                      r"\b(?:box|cooler|fan|heatsink) only\b|\bempty box\b", re.IGNORECASE),
    "mobo": re.compile(r"\bno (?:motherboard|mobo|board)\b|\b(?:motherboard|mobo|board) not included\b|"
                       r"\bwithout (?:a |the )?(?:motherboard|mobo|board)\b", re.IGNORECASE),
    "ram": re.compile(r"\bno (?:ram|memory)\b|\b(?:ram|memory) not included\b|\bwithout (?:ram|memory)\b",
                      re.IGNORECASE),
    "gpu": re.compile(r"\bno (?:gpu|graphics card|video card|graphics)\b|\b(?:gpu|graphics card) not included\b|"
                      r"\bwithout (?:a |the )?(?:gpu|graphics card|video card)\b", re.IGNORECASE),
}

# Talk about what a board supports or was tested with isn't in the box. Only the text before it is kept:
# "MSI B550 TOMAHAWK, supports Ryzen 5000 like the 5950X" -> "MSI B550 TOMAHAWK, "
SPEC_TALK = re.compile(r"support|compatib|up to|\bmax(?:imum)?\s+(?:of\b|\d|ram|memory|capacity)|upgrade|recommend|"
                       r"tested (?:with|on|in)|used with", re.IGNORECASE)

# Descriptions often come as one long paragraph. Each sentence is checked on its own, so one
# "not included" or "supports" doesn't throw away the rest of the paragraph.
SENTENCE_END = re.compile(r"(?<=[A-Za-z0-9)\]])[.!?]+\s+(?=[A-Z0-9*(])|\s*[;•|]\s*|\s+-\s+(?=[A-Z])")


def split_sentences(lines):
    return [s.strip() for line in lines for s in SENTENCE_END.split(line) if s and s.strip()]


# eBay store templates paste the seller's other listings under this heading.
OTHER_LISTINGS = re.compile(r"^\W*you (?:might|may) also like\W*$", re.IGNORECASE)
# "DOES NOT INCLUDE:" or "Also not included: RAM, drives" starts a list of what's missing.
EXCLUSION_LIST = re.compile(r"\b(?:not included|(?:does not|doesn'?t|do not) include)\s*:\s*(.*)", re.IGNORECASE)


def description_lines(listing):
    """The description, up to where it stops being about this listing."""
    lines = []
    for line in listing.get("description") or []:
        if OTHER_LISTINGS.search(line):
            break
        lines.append(line)
    return lines


LIST_ITEMS = re.compile(r"[,;/&]|\b(?:or|and)\b", re.IGNORECASE)


def excluded_entries(lines):
    """Each item named in a "not included" list, inline or on the lines under its heading."""
    entries, under_heading = [], False
    for line in lines:
        m = EXCLUSION_LIST.search(line)
        if m:
            under_heading = not m[1].strip()
            entries += LIST_ITEMS.split(m[1].split(". ")[0])
        elif under_heading:
            # A heading, a "label: value" line or a long sentence ends the list.
            under_heading = len(line) <= 80 and ":" not in line and not re.match(r"\W*(?:what'?s )?includ", line, re.I)
            if under_heading:
                entries += LIST_ITEMS.split(line)
    return entries


def detail_lines(listing, key):
    """The lines of the item specifics or description that can describe what's for sale."""
    lines = []
    source = description_lines(listing) if key == "description" else listing.get(key) or []
    for line in (split_sentences(source) if key == "description" else source):
        if NOT_INCLUDED.search(line):
            continue
        talk = SPEC_TALK.search(line)
        line = line[:talk.start()] if talk else line
        if line.strip():
            lines.append(line)
    return lines


# Parts with no price data. They're found so you can see them and type a value, and count as $0 until you do.
EXTRAS = [
    ("Cooler", re.compile(r"\b(?:aio|(?:liquid|water|air|cpu|stock)\s*cool(?:er|ing)|cooler|noctua\s*nh-\S+|hyper\s*212|wraith\s*\w+)\b", re.I)),
    ("PSU", re.compile(r"\b\d{3,4}\s?w(?:att)?\b(?:\s+\S+){0,3}?\s*(?:psu|power supply)|\bpsu\b|\bpower supply\b", re.I)),
    ("Storage", re.compile(r"\b\d+(?:\.\d+)?\s?(?:tb|gb)\b(?:\s+(?!\d+\s?(?:gb|tb)\b|ddr\d|ram\b)[\w-]+){0,4}?\s*(?:nvme|ssd|hdd|m\.2|sata|hard drive)"
                           r"(?:\s*(?:ssd|nvme))?\b|^\s*(?:storage|ssd|hdd|hard drive)\s*:", re.I)),
    ("Case", re.compile(r"\b(?:pc|computer|atx|matx|itx|mid[- ]?tower|full[- ]?tower)\s*case\b|\bmid[- ]?tower\b|\b(?:w/|with)\s*case\b", re.I)),
]

DETAIL_SOURCES = (("specifics", "item specifics"), ("description", "description"))
PRICE_RANK = {"exact": 2, "fallback": 1}

# These describe another system or a test setup, not what the seller is offering.
HISTORICAL_PARTS = re.compile(
    r"\b(?:my|our|the)\s+(?:(?:old|previous|former)\s+)?(?:pc|system|build)\s+(?:ran|had|used)\b|"
    r"\b(?:old|previous|replacement|new)\s+(?:pc|system|build)\b|"
    r"\b(?:i|we)\s+(?:have\s+)?upgraded\s+to\b|\b(?:tested|paired|benchmarked|used)\s+(?:it\s+)?(?:with|in|on)\b|"
    r"\bsystem\s+info\s+screenshot\b|\bshowing\b.{0,60}\brunning\s+(?:on|in)\b",
    re.I)
GPU_INCLUDED = re.compile(r"^\s*(?:gpu|graphics(?:\s+card)?|video\s*card)\s*:|"
                          r"\b(?:includes?|included|comes\s+with|bundled\s+with|equipped\s+with)\b", re.I)
# Sentences about memory that isn't a resellable stick in the box: what a board can take, an Optane
# drive, or memory soldered down.
NOT_A_RAM_STICK = re.compile(
    r"\b(?:memory|ram|dimm)\s+support|\d\s*gb\s+(?:\S+\s+)?supported\b|\bcan\s+(?:handle|hold|take|accept|support)\b|"
    r"\bif\s+you\s+(?:want|need|plan|wish|upgrade|decide)\b|"
    r"\boptane\b|\blpddr|\bsoldered\b|\bunified\s+memory\b|\bddr\d\s+on-?board\b|\bon-?board\s+ram\b", re.IGNORECASE)
PART_ALIASES = {"cpu": "cpu|processor", "mobo": "motherboard|mobo|board", "ram": "ram|memory",
                "gpu": "gpu|graphics(?: card)?|video card"}


def part_excluded(part, listing):
    aliases = PART_ALIASES[part]
    before = r"\b(?:no|without|w/o|missing)\s+(?:a\s+|the\s+)?(?:" + aliases + r")\b" + NOT_A_COOLER
    after = r"\b(?:" + aliases + r")\s*:?\s*(?:is\s+)?(?:not included|missing|removed|not supplied|sold separately)\b"
    description = description_lines(listing)
    # The entry must be the part itself: "Motherboard box" and "CPU cooler" are accessories.
    listed = r"\W*(?:(?:a|any|the)\s+)?(?:" + aliases + r")(?:\s+(?:modules?|sticks?|chips?))?\s*(?:$|[(.!)])"
    if any(re.match(listed, entry, re.I) for entry in excluded_entries(description)):
        return True
    lines = [listing["title"], *(listing.get("specifics") or []), *description]
    for line in lines:
        if re.search(before + "|" + after, line, re.I):
            return True
        pattern = GPU_NAME if part == "gpu" else CPU_NAME if part == "cpu" else None
        for model in pattern.finditer(line) if pattern else []:
            if re.match(r"\s*(?:is\s+)?(?:not included|sold separately|removed)\b", line[model.end():], re.I):
                return True
            if re.search(r"\b(?:no|without)\s*$", line[:model.start()], re.I):
                return True
    return False


def part_detail_lines(part, listing, key, require_inclusion=False):
    lines = [line for line in detail_lines(listing, key) if not HISTORICAL_PARTS.search(line)]
    if part == "ram":
        # detail_lines cuts at "support", so test the whole sentence before the cut.
        source = split_sentences(description_lines(listing)) if key == "description" else listing.get(key) or []
        unfit = [line for line in source if NOT_A_RAM_STICK.search(line)]
        lines = [line for line in lines if not any(whole.startswith(line) for whole in unfit)]
    if part == "gpu" and require_inclusion:
        lines = [line for line in lines if GPU_INCLUDED.search(line)]
    return lines


def damage_mention(text):
    for match in MOBO_JUNK.finditer(text):
        prefix = re.split(r"[.;!?]|\b(?:but|however)\b", text[:match.start()], flags=re.I)[-1]
        negated = r"\b(?:no|without|never|not)\s+(?:(?:known|physical|any|signs?|of|bent|pins?|broken|damaged|ports?|or|and)\b[\s,]*)*$"
        if not re.search(negated, prefix, re.I):
            return match
    return None


def soldered_ram(listing):
    """True when the memory is part of the board (laptop boards, mini PCs), so it can't be sold on its own."""
    specifics = listing.get("specifics") or []
    if any(re.match(r"memory type:.*lpddr|number of memory slots:\s*0\s*$", line, re.I) for line in specifics):
        return True
    return any(re.search(r"\blpddr|raspberry\s*pi", line, re.I)
               for line in [listing["title"], *description_lines(listing)])


# The seller says it doesn't work. "Untested" is only flagged.
BROKEN = re.compile(r"\bnot\s+working\b|\bfor\s+(?:parts|repair)\b|\bparts\s*(?:/|or)\s*repair\b|\bdefective\b|"
                    r"\bno\s+post\b(?!\s*(?:issues?|problems?))", re.IGNORECASE)


def rank(price):
    return PRICE_RANK.get(price["kind"], 0) if price else 0


# --- Finding one part ---

def mobo_by_chipset(text):
    """A board with no brand in the text, by chipset alone: "B660M Motherboard" -> "B660M"."""
    for word in text.upper().replace("(", " ").replace(")", " ").split():
        m = CHIPSET.match(word.strip(",.;:[]\"'"))
        if m and re.search(r"[A-Z]", m.group(1)):  # skip bare numbers like "970" (usually a GTX 970)
            return m.group(1)
    return None


def cpu_models(text):
    """Every CPU model in the text, across all families. A match inside an earlier family's match is the same chip."""
    taken, found = [], []
    for brand, pat, fmt in MODEL_PATTERNS:
        for m in pat.finditer(text):
            if any(m.start() < end and start < m.end() for start, end in taken):
                continue  # "Xeon E5645" already covers "E5645"
            taken.append(m.span())
            found.append(fmt(m))
    return list(dict.fromkeys(found))


def find_ram(text, hints):
    """The prices.csv name for the RAM in text, or None. See find_part for hints."""
    gens = (hints.get("gen") or "").split("|")
    best = None
    for gen in gens:  # "DDR4|DDR5": try both and keep the cheaper, so the value is never overstated
        t = add_ram_generation(text, gen or None, hints.get("loose"))
        if hints.get("sodimm") and not LAPTOP_RAM.search(t):
            t += " SODIMM"
        found = extract_ram(t)
        if not found:
            continue
        model = found[1]
        # "16GB DDR4" doesn't say if it's one stick or two. extract_ram reads it as 1x16GB, which sells
        # for less than 2x8GB. Price it as the average 16GB DDR4 kit instead, when there's data for that.
        if "(1x" in model and not ONE_STICK.search(t):
            average = " ".join(model.split()[:3])
            if ("ram", average) in PRICES:
                model = average
        price = lookup("ram", model)
        if best is None or (price and (best[1] is None or price["value"] < best[1]["value"])):
            best = (model, price)
    return best[0] if best else None


def find_part(part, text, allow_chipset=True, ram=None):
    """
    Return (model, problem). model is the prices.csv name, or None if it couldn't be identified.
    ram: hints for reading RAM.
        gen     the DDR type to assume when none is written ("DDR4", or "DDR4|DDR5" when either fits)
        sodimm  True when the RAM is laptop size (mini PCs, laptops)
        loose   True for a PC's title, where a bare "16GB" is the RAM
    """
    text = clean_title(part, text)
    if part == "cpu":
        models = [m for m in cpu_models(text) if not CPU_SERIES.search(m)]
        if len(models) > 1:
            return None, f"several CPU models ({', '.join(models)})"
        return (models[0], None) if models else (None, None)
    if part == "ram":
        return find_ram(text, ram or {}), None
    if part == "gpu":
        mentions = list(re.finditer(r"\b(?:RTX|GTX|GT|RX|Arc)\s*-?\s*[AB]?\d{3,4}(?:\s*(?:Ti|Super|XTX|XT|GRE))*", text, re.I))
        if len(mentions) > 1:
            models = []
            for i, mention in enumerate(mentions):
                end = mentions[i + 1].start() if i + 1 < len(mentions) else len(text)
                found = extract_gpu(text[mention.start():end])
                if found:
                    models.append(found[1])
            if models:
                model = best_model(part, models)
                return (model, None) if model else (None, f"several GPU models ({', '.join(dict.fromkeys(models))})")
    extract = {"mobo": extract_mobo, "gpu": extract_gpu}[part]
    found = extract(text)
    if found:
        return found[1], None
    if part == "mobo" and allow_chipset:
        return mobo_by_chipset(text), None
    if part == "gpu":
        old = OLD_RADEON.search(text)
        if old and re.search(r"radeon|\bamd\b|\bati\b|graphics|video", text, re.IGNORECASE):
            name = f"{old[1].upper()} {old[2]}{old[3].upper()}" if old[1] else f"HD {old[4]}"
            return f"Radeon {name}", None
    return None, None


def same_part(part, a, b):
    """True when two names found for a part are the same item described with more or less detail."""
    if a == b:
        return True
    if part == "gpu":
        base_a, base_b = (re.sub(r" \d+GB$| \(VRAM unknown\)$", "", m) for m in (a, b))
        return base_a == base_b and ("unknown" in a or "unknown" in b)
    if part == "mobo" and (a.startswith(b + " ") or b.startswith(a + " ")):
        return True
    if part == "ram":  # "DDR4 Desktop 16GB (1x16GB)" and "DDR4 Desktop 16GB (2x8GB) 3200": same type and size
        return a.split()[:3] == b.split()[:3]
    return False


def best_model(part, models):
    """The most precise of several names for one part, or None if they name different parts."""
    if any(not same_part(part, a, b) for a in models for b in models):
        return None
    return max(models, key=lambda m: (rank(lookup(part, m)), "unknown" not in m, len(m)))


def find_in_details(part, listing, ram=None, require_inclusion=False):
    """
    Look for a part in the item specifics, then the description, line by line.
    Returns (model, problem, source). If a source names several different models, none is picked.
    """
    sources = [(label, part_detail_lines(part, listing, key, require_inclusion)) for key, label in DETAIL_SOURCES]
    for allow_chipset in (False, True):  # a full board name anywhere beats a bare chipset
        found = {}  # model -> where it was first seen
        for label, lines in sources:
            for line in lines:
                model, line_problem = find_part(part, line, allow_chipset, ram)
                if line_problem:
                    return None, f"the {label} has {line_problem}", label
                if model:
                    found.setdefault(model, label)
        if not found:
            continue
        # The specifics and description agree: take the most precise name from either.
        model = best_model(part, list(found))
        if model:
            return model, None, found[model]
        # They disagree: the first source that agrees with itself wins.
        for label, _ in sources:
            models = [m for m, src in found.items() if src == label]
            if models:
                model = best_model(part, models)
                if model:
                    return model, None, label
                return None, f"the {label} names several ({', '.join(models[:4])})", label
    return None, None, None


_EXTRA_EXCLUDED_BEFORE = re.compile(
    r"\b(?:no|without|missing|not\s+included|w/o|excl(?:uding)?)\s+(?:a\s+|an\s+|the\s+|any\s+|cpu\s+|pc\s+)?$",
    re.IGNORECASE,
)
_EXTRA_EXCLUDED_AFTER = re.compile(
    r"^\s*(?:is\s+)?(?:not\s+included|missing|removed|absent|none)\b",
    re.IGNORECASE,
)


def find_extras(listing):
    """Coolers, PSUs, storage and cases. First non-excluded match per kind, title first."""
    sources = [("title", [listing["title"]])] + [
        (label, detail_lines(listing, key)) for key, label in DETAIL_SOURCES]
    extras = []
    for name, pattern in EXTRAS:
        for label, lines in sources:
            model = None
            for line in lines:
                for m in pattern.finditer(line):
                    prefix = line[max(0, m.start() - 32):m.start()]
                    suffix = line[m.end():m.end() + 28]
                    if _EXTRA_EXCLUDED_BEFORE.search(prefix) or _EXTRA_EXCLUDED_AFTER.search(suffix):
                        continue
                    # "Cooler: Noctua NH-D15" -> use the part after the colon as the name
                    label_part, colon, value = line.partition(":")
                    if colon and m.start() < len(label_part):
                        val_clean = value.strip()
                        if not val_clean or re.fullmatch(r"(?:no|none|n/a|not\s+included|missing)", val_clean, re.I):
                            continue
                        model = val_clean
                    else:
                        model = m[0].strip()
                    break
                if model:
                    break
            if model:
                extras.append({"name": name, "model": model[:60], "source": label})
                break
    return extras


def make_part(part, model, price, quantity=1, source="title"):
    """One row of the parts breakdown. price is a lookup() result, or None for no data."""
    row = {"part": part, "name": PART_NAMES[part], "model": model, "quantity": quantity, "source": source}
    if price is None:
        return {**row, "value": 0.0, "sales": 0, "confidence": "none", "kind": "no data", "priced_as": None}
    return {**row, "value": round(price["value"] * quantity, 2), "sales": price["sales"],
            "confidence": price["confidence"], "kind": price["kind"], "priced_as": price["priced_as"]}


def price_text(part, text):
    """Price a part typed by hand on the evaluate page. Returns a parts row, or raises ValueError."""
    model, problem = find_part(part, text)
    if problem:
        raise ValueError(f"Found {problem}. Type just one.")
    if not model:
        raise ValueError(f"Couldn't identify a {PART_NAMES[part]} in '{text}'. Type a value instead.")
    return make_part(part, model, lookup(part, model), source=None)


# --- Scoring a listing ---

def listing_kind(title, search):
    """What to look for in this listing: (parts, required, quantity, excluded, flags)."""
    flags = []
    parts, required = list(search["parts"]), list(search["required"])
    if len(parts) == 1 and BUNDLE.search(title):
        parts = list(PART_NAMES)
        flags.append(f"Bundle in the {search['name']} search: every part in it was priced.")
    lot = LOT.search(title)
    quantity = int(next(g for g in lot.groups() if g)) if lot else 1
    # "Lot of 2 i5-8500 + MSI B450" doesn't say what the 2 applies to, so only a lot of one kind of part counts.
    if quantity > 1 and sum(1 for p in parts if find_part(p, title)[0]) > 1:
        flags.append(f"Title says {quantity} pieces but names several parts. Values not multiplied, check the count.")
        quantity = 1
    if quantity > 1:
        flags.append(f"Lot of {quantity}: each part's value multiplied by {quantity}. Check every unit matches the title.")
    else:
        quantity = 1
    named = [TITLE_NO_PART[m[1].split()[0].lower()] for m in TITLE_NO.finditer(title)]
    named += [part for part in parts if TITLE_EXCLUDES[part].search(title)]  # "RAM not included"
    excluded = []
    for part in dict.fromkeys(named):
        if part in parts:
            parts.remove(part)
            required = [p for p in required if p != part]
            excluded.append({"part": part, "name": PART_NAMES[part]})
            flags.append(f"Title says the {PART_NAMES[part]} isn't included. Counted as $0.")
    return parts, required, quantity, excluded, flags


def score_listing(listing, search):
    """
    listing: dict with title, price, shipping (None if unknown) and anything else to pass through.
             Optional: specifics and description (lists of text lines), searched for parts the title doesn't name.
    search:  one entry from config.SEARCHES.
    Returns the listing with parts, extras, parts_value, tax, profit, confidence and flags added.
    """
    title = listing["title"]
    if ACCESSORY.search(title):
        flags = ["Looks like an accessory or an empty box, not the part itself. Not valued."]
        return with_totals(listing, search, [], [], [], flags)

    has_details = bool(listing.get("specifics") or listing.get("description"))
    wanted, required, quantity, missing, flags = listing_kind(title, search)  # missing starts with excluded parts
    for part in list(wanted):
        if part_excluded(part, listing):
            wanted.remove(part)
            missing.append({"part": part, "name": PART_NAMES[part]})
            flags.append(f"Listing says the {PART_NAMES[part]} isn't included. Counted as $0.")
    if "ram" in wanted and soldered_ram(listing):
        wanted.remove("ram")
        flags.append("RAM is soldered to the board, so it has no separate resale value.")
    risky = quantity > 1  # True when a flag means the profit is a guess
    prebuilt = bool(PREBUILT.search(title))
    small = bool(SMALL_PC.search(title))
    parts = []
    from_details = []  # parts found in the item specifics or description, not the title

    found = {}  # part -> model, so RAM can take its DDR type from the CPU and board
    for part in wanted:
        name = PART_NAMES[part]
        ram_gen, gen_source, hints = None, None, None
        if part == "ram":
            ram_gen, gen_source = ram_generation(listing, found.get("cpu"), found.get("mobo"))
            mobile = bool(found.get("cpu") and MOBILE_CPU.search(found["cpu"]))
            hints = {"gen": ram_gen, "sodimm": small or mobile}
        title_hints = {**hints, "loose": "cpu" in found} if hints else None
        model, problem = find_part(part, title, ram=title_hints)
        price = lookup(part, model) if model else None
        source = "title"
        # Title first. Use the item specifics or description when the title doesn't name the part,
        # or when they name it precisely enough to get a better price (exact instead of a chipset average).
        vague = model is not None and "unknown" in model  # "RTX 2060 (VRAM unknown)"
        if has_details and not problem and (rank(price) < 2 or vague):
            is_combo = bool(search.get("combo")) or "combo" in str(search.get("name") or "").lower()
            d_model, d_problem, d_source = find_in_details(part, listing, hints,
                require_inclusion=is_combo or bool(BUNDLE.search(title)))
            d_price = lookup(part, d_model) if d_model else None
            if model is None and d_problem:
                problem = d_problem
            elif d_model and (model is None or rank(d_price) > rank(price)
                              or (vague and "unknown" not in d_model and rank(d_price) == rank(price))):
                model, price, source = d_model, d_price, d_source

        if problem:
            flags.append(f"{name}: {problem}. Counted as $0.")
        if model is None:
            if part in required or problem:
                missing.append({"part": part, "name": name})
            if part in required and not problem:
                if part == "mobo" and prebuilt:
                    flags.append("Prebuilt PC: its board can't be priced on its own. Counted as $0.")
                else:
                    where = "the listing" if has_details else "title"
                    flags.append(f"{name} not identified in {where}. Counted as $0.")
            continue

        found[part] = model
        row = make_part(part, model, price, quantity, source)
        parts.append(row)
        if part == "ram" and ram_gen:
            plain_hints = {**hints, "gen": None}
            plain = (find_part(part, title, ram={**plain_hints, "loose": "cpu" in found})[0] if source == "title"
                     else find_in_details(part, listing, plain_hints)[0])
            if plain != model:
                gen = model.split()[0]
                if ram_gen == EITHER:
                    row["confidence"] = "low"
                    flags.append(f"RAM type not stated, and {gen_source} takes DDR4 or DDR5. "
                                 f"Priced as the cheaper, {gen}.")
                else:
                    flags.append(f"RAM type not stated with the RAM. {gen} taken from {gen_source}.")
        if price is None:
            flags.append(config.PRICE_REVIEWS.get((part, model)) or
                         f"No price data for {name} '{model}'. Counted as $0.")
        elif part == "mobo" and price["kind"] == "fallback":
            risky = True
            if model == price["priced_as"]:
                flags.append(f"Board brand and model unknown, priced as an average {model} board.")
            else:
                flags.append(f"No sold data for '{model}', priced as an average {price['priced_as']} board.")
        if source != "title":
            from_details.append(name)
        if "VRAM unknown" in model:
            flags.append("GPU memory size not in the listing. Check it.")

    if from_details:
        flags.append(f"Found outside the title: {', '.join(from_details)}. Check they're included.")

    extras = find_extras(listing)
    if extras:
        names = ", ".join(f"{e['name']} ({e['model']})" for e in extras)
        flags.append(f"No price data for: {names}. Counted as $0.")

    junk = next((m for m in map(damage_mention, description_lines(listing)) if m), None)
    if junk:
        flags.append(f"Description mentions '{junk[0]}'. Values assume working parts.")
    if damage_mention(title):
        flags.append("Title suggests parts may be damaged or untested. Values assume working parts.")
    if junk or damage_mention(title):
        risky = True
    if BROKEN.search(title) or "not working" in (listing.get("condition") or "").lower():
        for row in parts:
            row.update(value=0.0, confidence="none")
        flags.append("Sold as not working or for parts. Working-part prices don't apply, so nothing is valued.")
        risky = True
    return with_totals(listing, search, parts, missing, extras, flags, risky)


_DEAD_PLATFORM_RE = re.compile(
    r"\b(?:i[3579]-[1-7]\d{3}[a-z]?|pentium|celeron|core\s*2|xeon|epyc|threadripper|"
    r"ryzen\s*3\s*[123]\d{2}0g?|a320|gt\s*7[13]0|gtx\s*(?:7[56]0|9[56]0)|rx\s*(?:4[678]0|5[56]0)|"
    r"h110|b150|h170|z170|b250|h270|z270|x99|x79|x299|x399|trx40|"
    r"optiplex|elitedesk|prodesk|thinkcentre|alienware|aurora|m32cd|supermicro)\b",
    re.IGNORECASE,
)


def classify_flip_ready(listing, parts, flags):
    """True when a listing is a clean, high-liquidity local PC flip candidate."""
    title = listing.get("title") or ""
    flags_low = " ".join(flags or []).lower()
    if any(bad in flags_low for bad in ("damaged", "not working", "for parts", "untested", "as-is", "prebuilt pc")):
        return False, "Defect, untested, or OEM prebuilt flag"
    if _DEAD_PLATFORM_RE.search(title):
        return False, "Older, server, or OEM platform (low local flip demand)"
    for p in parts:
        if _DEAD_PLATFORM_RE.search(p.get("model") or ""):
            return False, f"Low local flip demand ({p.get('model')})"
    return True, ""


# --- Gaming hardware minimums ---
# The floors live in config.GAMING_MIN_SPEC so they can be changed without touching code.
# Defaults: Intel i7-8700 / i5-10400 / i3-12100, Ryzen 5 2600 / Ryzen 7 2700, GTX 1070 / GTX 1660,
# RX 5600 XT / RX Vega 56, Arc A580 / B570, no DDR3 or LGA1151-v1 / HEDT / A320 boards, DDR4+ desktop RAM.
_LEGACY_CPU_RE = re.compile(
    r"\b(?:xeon|pentium|celeron|core\s*2|atom|athlon|phenom|fx[-\s]?\d{3,4}|a[468]|a1[02]|"
    r"threadripper|epyc|sempron|opteron)\b",
    re.IGNORECASE,
)
_WORKSTATION_GPU_RE = re.compile(
    r"^(?:RTX\s+A\d+|Quadro\b|Tesla\b|T(?:400|600|1000)\b)",
    re.IGNORECASE,
)
AMD_SUFFIX_RANK = {"": 0, "GRE": 1, "XT": 2, "XTX": 3}


def min_spec(key):
    return config.GAMING_MIN_SPEC[key]


def _intel_cpu_key(text):
    """(tier, model number) for "i7-8700", "Core i5-10400F", or None."""
    m = re.match(r"^(?:Core\s+)?i([3579])[\s-]?(\d{4,5})([a-z]{0,3})$", text.strip(), re.IGNORECASE)
    return (int(m[1]), int(m[2])) if m else None


def _amd_gpu_rank(text):
    """Sort key for "RX 5600 XT": model number then suffix (GRE < XT < XTX), or None."""
    m = re.match(r"^RX\s+(\d{4})(?:\s+(XTX|XT|GRE))?\b", text.strip(), re.IGNORECASE)
    return (int(m[1]), AMD_SUFFIX_RANK[(m[2] or "").upper()]) if m else None


def cpu_meets_min_spec(model):
    """Return (meets_minimum, reason) for a parsed CPU model under config.GAMING_MIN_SPEC."""
    m_str = (model or "").strip()
    if not m_str:
        return True, ""
    if MOBILE_CPU.search(m_str):
        return False, f"Mobile CPU ({m_str})"
    m = re.match(r"^Core\s+Ultra\s+([3579])\s+\d{3}", m_str, re.IGNORECASE)
    if m:
        if int(m[1]) >= min_spec("core_ultra_min_tier"):
            return True, ""
        return False, f"Below minimum Intel CPU ({m_str}; min Core Ultra {min_spec('core_ultra_min_tier')})"
    key = _intel_cpu_key(m_str)
    if key:
        allowed = {_intel_cpu_key(a) for a in min_spec("intel_cpu_allow")}
        if key in allowed:
            return True, ""
        tier, num = key
        gen = num // 1000
        floors = min_spec("intel_cpu_floors")
        band = max((g for g in floors if g <= gen), default=None)
        if band is None:
            lowest = floors[min(floors)]
            return False, f"Below minimum Intel CPU ({m_str}; generation {gen} is too old, min {lowest})"
        floor_tier, floor_num = _intel_cpu_key(floors[band])
        if tier > floor_tier or (tier == floor_tier and num >= floor_num):
            return True, ""
        return False, f"Below minimum Intel CPU ({m_str}; min {floors[band]})"
    m = re.match(r"^Ryzen\s+([3579])\s+(?:PRO\s+)?(\d{4})([a-z0-9]{0,4})$", m_str, re.IGNORECASE)
    if m:
        if int(m[1]) >= min_spec("ryzen_min_tier") and int(m[2]) >= min_spec("ryzen_min_number"):
            return True, ""
        return False, (f"Below minimum AMD CPU ({m_str}; min Ryzen {min_spec('ryzen_min_tier')} "
                       f"{min_spec('ryzen_min_number')})")
    if _LEGACY_CPU_RE.search(m_str):
        return False, f"Legacy or server CPU ({m_str})"
    return True, ""


def gpu_meets_min_spec(model):
    """Return (meets_minimum, reason) for a parsed GPU model under config.GAMING_MIN_SPEC."""
    m_str = (model or "").strip()
    if not m_str:
        return True, ""
    base = re.sub(r"\s+(?:\d+GB|\(VRAM unknown\))$", "", m_str, flags=re.IGNORECASE).strip()
    if _WORKSTATION_GPU_RE.match(base):
        return False, f"Workstation GPU ({m_str})"
    m = re.match(r"^(?:RTX|GTX)\s+(\d{3,4})\b", base, re.IGNORECASE)
    if m:
        num = int(m[1])
        floors = min_spec("nvidia_gpu_floors")
        series = num // 100 if num >= 1000 else 0  # 3-digit cards (GTX 970) are older than every series
        if series in floors:
            ok = num >= floors[series]
        elif series > max(floors):  # a series newer than the config: same tier as the newest floor
            ok = num % 100 >= floors[max(floors)] % 100
        else:
            ok = False
        if ok:
            return True, ""
        return False, f"Below minimum NVIDIA GPU ({m_str}; min {', '.join(str(v) for v in floors.values())})"
    if re.match(r"^GT\s+\d+", base, re.IGNORECASE):
        return False, f"Below minimum NVIDIA GPU ({m_str}; GT cards are not gaming cards)"
    m = re.match(r"^(?:RX\s+)?Vega\s+(\d+)\b", base, re.IGNORECASE)
    if m:
        if int(m[1]) >= min_spec("amd_vega_min"):
            return True, ""
        return False, f"Below minimum AMD GPU ({m_str}; min RX Vega {min_spec('amd_vega_min')})"
    if re.match(r"^Radeon\s+VII\b", base, re.IGNORECASE):
        return True, ""
    rank = _amd_gpu_rank(base)
    if rank:
        floors = min_spec("amd_gpu_floors")
        series = rank[0] // 1000
        floor = floors.get(series)
        if floor is None and series > max(floors):
            floor = floors[max(floors)]  # a newer series: compare the tier digits with the newest floor
            ok = (rank[0] % 1000, rank[1]) >= (_amd_gpu_rank(floor)[0] % 1000, _amd_gpu_rank(floor)[1])
        else:
            ok = floor is not None and rank >= _amd_gpu_rank(floor)
        if ok:
            return True, ""
        return False, f"Below minimum AMD GPU ({m_str}; min {floor or ', '.join(floors.values())})"
    if re.match(r"^(?:RX\s+\d{3}|R[579]\s+\d{3}X?|HD\s+\d{4})\b", base, re.IGNORECASE):
        return False, f"Below minimum AMD GPU ({m_str}; min {', '.join(min_spec('amd_gpu_floors').values())})"
    m = re.match(r"^Arc\s+([A-Z])(\d{3})\b", base, re.IGNORECASE)
    if m:
        floors = min_spec("intel_gpu_floors")
        series, num = m[1].upper(), int(m[2])
        if series in floors:
            ok = num >= floors[series]
        else:
            ok = series > max(floors)
        if ok:
            return True, ""
        return False, f"Below minimum Intel GPU ({m_str})"
    return True, ""


def mobo_meets_min_spec(model):
    """Return (meets_minimum, reason) for a motherboard under config.GAMING_MIN_SPEC."""
    m_str = (model or "").strip()
    if not m_str:
        return True, ""
    if board_generation(m_str) == "DDR3":
        return False, f"Legacy DDR3 motherboard ({m_str})"
    chipsets = "|".join(re.escape(c) for c in min_spec("obsolete_board_chipsets"))
    if chipsets and re.search(r"(?<![A-Z0-9])(?:" + chipsets + r")[A-Z0-9-]*\b", m_str, re.IGNORECASE):
        return False, f"Obsolete or HEDT chipset ({m_str})"
    return True, ""


def ram_meets_min_spec(model):
    """Return (meets_minimum, reason) for RAM under config.GAMING_MIN_SPEC."""
    m_str = (model or "").strip()
    m = re.match(r"^DDR(\d)\b", m_str, re.IGNORECASE)
    if m and int(m[1]) < min_spec("ram_min_ddr"):
        return False, f"Legacy RAM ({m_str})"
    if re.search(r"\b(?:Laptop|SODIMM|Server)\b", m_str, re.IGNORECASE):
        return False, f"Not desktop gaming memory ({m_str})"
    size = re.search(r"\b(\d+)GB\b", m_str)
    if size and int(size[1]) < min_spec("ram_min_total_gb"):
        return False, f"Too little memory for a gaming build ({m_str}; min {min_spec('ram_min_total_gb')}GB)"
    return True, ""


# Variants that never belong in a gaming desktop, whatever the model name says.
UNSUPPORTED_VARIANTS = [
    ("engineering sample", re.compile(r"\bengineering\s+samples?\b|\bconfidential\b|\b(?:ES|QS)\b(?!\s*-)", re.IGNORECASE)),
    ("mining card", re.compile(r"\bcmp\s*\d{2,3}\s*hx\b|\bmining\s+(?:edition|card|version|only)\b|"
                               r"\bno\s+(?:video|display)\s+(?:outputs?|ports?)\b|\bheadless\b", re.IGNORECASE)),
    ("laptop or MXM graphics", re.compile(r"\b(?:laptop|mobile|notebook)\s+(?:gpu|graphics|version)\b|\bmax-?q\b|"
                                          r"\bmxm\b", re.IGNORECASE)),
    ("Mac edition", re.compile(r"\bmac\s*(?:pro\s+)?(?:edition|version|flashed)\b|\bfor\s+(?:apple\s+)?mac\s*pro\b",
                               re.IGNORECASE)),
    ("server memory", SERVER_RAM_STRICT),
]


_DESC_DISCLAIMER_NEG = re.compile(
    r"\b(?:not\s+(?:for|compatible|supported|a|an)|does\s+not\s+(?:fit|work|support)|won'?t\s+(?:fit|work)|"
    r"incompatible\s+with|non[- ]?(?:ecc|registered|server|sodimm))\b",
    re.IGNORECASE,
)


def _match_non_negated_desc(pattern, desc_lines):
    """Find pattern in description lines, ignoring negated compatibility disclaimers ('NOT for laptops (needs SODIMM)')."""
    for line in desc_lines:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", line or ""):
            m = pattern.search(sentence)
            if m and not _DESC_DISCLAIMER_NEG.search(sentence[:m.start()]):
                return m
    return None


def unsupported_variant(listing, parts):
    """A reason string when the title, specifics, or description name a variant gaming builds can't use, else ""."""
    kinds = {p.get("part") for p in parts or []}
    title = listing.get("title") or ""
    specifics = list(listing.get("specifics") or [])
    desc = description_lines(listing)
    lines = [title, *specifics]
    ram_lines = [*lines, *desc]
    if "ram" in kinds:
        for line in lines:
            m = LAPTOP_RAM.search(line)
            if m:
                return f"Unsupported variant: laptop SODIMM memory ('{m[0]}')"
        for line in desc:
            m = SODIMM_PART_NUMBERS.search(line)
            if m:
                return f"Unsupported variant: laptop SODIMM memory ('{m[0]}')"
        m = _match_non_negated_desc(SODIMM_STRICT, desc)
        if m:
            return f"Unsupported variant: laptop SODIMM memory ('{m[0]}')"
    for label, pattern in UNSUPPORTED_VARIANTS:
        if label == "laptop or MXM graphics" and "gpu" not in kinds:
            continue
        if label == "server memory" and "ram" not in kinds:
            continue
        for line in lines:
            m = pattern.search(line)
            if m:
                return f"Unsupported variant: {label} ('{m[0]}')"
        if label == "server memory":
            for line in desc:
                m = SERVER_RAM_PART_NUMBERS.search(line)
                if m:
                    return f"Unsupported variant: {label} ('{m[0]}')"
            m = _match_non_negated_desc(pattern, desc)
            if m:
                return f"Unsupported variant: {label} ('{m[0]}')"
    if "ram" in kinds:
        # Bare green OEM pulls and no-heatsink modules are not gaming desktop RAM kits.
        is_gaming_line = bool(DESKTOP_GAMING_RAM.search(title))
        for line in ram_lines:
            m = NO_HEATSINK_RAM.search(line)
            if m:
                return f"Unsupported variant: bare OEM memory ('{m[0]}')"
            if not is_gaming_line:
                m = OEM_BARE_RAM.search(line)
                if m:
                    return f"Unsupported variant: bare OEM memory ('{m[0]}')"
    return ""


def meets_min_flip_spec(listing, parts):
    """Return (True, '') if every identified part meets config.GAMING_MIN_SPEC, else (False, reason)."""
    variant = unsupported_variant(listing, parts)
    if variant:
        return False, variant
    for p in parts or []:
        kind = p.get("part")
        model = p.get("model") or ""
        if kind == "cpu":
            ok, reason = cpu_meets_min_spec(model)
        elif kind == "gpu":
            ok, reason = gpu_meets_min_spec(model)
        elif kind == "mobo":
            ok, reason = mobo_meets_min_spec(model)
        elif kind == "ram":
            ok, reason = ram_meets_min_spec(model)
        else:
            ok, reason = True, ""
        if not ok:
            return False, reason
    return True, ""


def apply_mobo_build_cap(parts, flags, force=False):
    """
    Cap inflated replacement-scarcity motherboard values for local PC builds.
    In a combo with a CPU, a board's build value is capped at:
      min(MOBO_MAX_BUILD_VALUE, max(MOBO_MIN_WORKING_FLOOR, cpu_value * MOBO_CPU_RATIO_CAP))
    Outside a combo, it is still capped at MOBO_MAX_BUILD_VALUE.
    """
    import prices
    if not force and (not config.MOBO_BUILD_CAP_ENABLED or len(prices.PRICES) < 100):
        return False
    mobo = next((p for p in parts if p.get("part") == "mobo" and p.get("value", 0) > 0), None)
    if not mobo:
        return False
    # Make cap calculation idempotent across Stage-2 repricing passes.
    flags[:] = [f for f in flags if not f.startswith("Motherboard build value capped at ")]
    if "raw_value" in mobo and mobo.get("kind") != "active_bin":
        mobo["value"] = mobo.pop("raw_value")
    cpu = next((p for p in parts if p.get("part") == "cpu" and p.get("value", 0) > 0), None)
    cap = config.MOBO_MAX_BUILD_VALUE
    reason = f"local-build ceiling ${config.MOBO_MAX_BUILD_VALUE:.0f}"
    if cpu:
        ratio_cap = round(max(config.MOBO_MIN_WORKING_FLOOR, cpu["value"] * config.MOBO_CPU_RATIO_CAP), 2)
        if ratio_cap < cap:
            cap = ratio_cap
            reason = f"{config.MOBO_CPU_RATIO_CAP:.2f}x paired CPU (${cpu['value']:.2f})"
    if mobo["value"] > cap:
        raw = mobo["value"]
        mobo["raw_value"] = raw
        mobo["value"] = round(cap, 2)
        flags.append(f"Motherboard build value capped at ${cap:.2f} (eBay market ${raw:.2f}; {reason}).")
        return True
    return False


def with_totals(listing, search, parts, missing, extras, flags, risky=False):
    """Adds the tax, parts value and profit to a scored listing. risky: a flag means the profit is a guess."""
    apply_mobo_build_cap(parts, flags)
    shipping = listing.get("shipping")
    shipping_unknown = shipping is None or bool(listing.get("shipping_unknown"))
    if shipping_unknown:
        risky = True
        flags.append("Shipping cost unknown. Counted as $0.")
        shipping = 0.0

    price = listing["price"]
    taxable = price + shipping if config.TAX_ON_SHIPPING else price
    tax = round(taxable * config.SALES_TAX_RATE, 2)
    cost = round(price + shipping + tax, 2)
    parts_value = round(sum(p["value"] for p in parts), 2)
    profit = round(parts_value - cost, 2)
    flip_ready, flip_note = classify_flip_ready(listing, parts, flags)
    min_spec_ok, min_spec_note = meets_min_flip_spec(listing, parts)

    # Low when any price is thin, a required part is missing, or a flag means the profit is a guess.
    low = not parts or bool(missing) or risky or any(p["confidence"] != "high" for p in parts)
    result = {
        **listing,
        "search": search["name"],
        "shipping_unknown": shipping_unknown,
        "shipping": shipping,
        "parts": parts,
        "missing": missing,
        "extras": extras,
        "parts_value": parts_value,
        "tax": tax,
        "profit": profit,
        "spread_is_deal": profit >= config.MIN_PROFIT,  # legacy dollar spread, for the manual and specialist tools
        "confidence": "low" if low else "high",
        "flip_ready": flip_ready,
        "flip_note": flip_note,
        "meets_min_spec": min_spec_ok,
        "min_spec_note": min_spec_note,
        "flags": flags,
    }
    import local_flip
    lf = local_flip.estimate_local_flip(result, parts, extras=extras)
    result["local_flip"] = lf
    result["local_profit"] = lf["local_profit"]
    result["local_roi_pct"] = lf["local_roi_pct"]
    result["is_local_deal"] = lf["is_local_deal"]
    import deal_decision
    return deal_decision.apply(result, search)


def ddr3_combo(listing):
    """Exclude supported DDR3 identifications, keeping unknown platforms for review."""
    lines = [listing["title"], *part_detail_lines("ram", listing, "specifics"), *part_detail_lines("ram", listing, "description")]
    if any(re.search(r"\b(?:DDR\s*3L?\b|PC3L?[-\s])", line, re.I) for line in lines):
        return True
    for line in lines:
        board = find_part("mobo", line)[0]
        cpu = find_part("cpu", line)[0]
        if board and board_generation(board) == "DDR3":
            return True
        if cpu and cpu_generation(cpu) == "DDR3":
            return True
    return False


# --- Running a search: query groups, paging and coverage ---

def query_groups(search, max_chars=None):
    """
    The q strings to send for one search. A "families" list is packed into OR groups like
    "(rtx,arc,rx 7600)" of at most max_chars characters (config.SEARCH_QUERY_MAX_CHARS), so a long list
    is split instead of cut off. A search with "q" sends it as is. A search with neither sends no q.
    """
    max_chars = max_chars or config.SEARCH_QUERY_MAX_CHARS
    families = [str(f).strip() for f in search.get("families") or [] if str(f).strip()]
    if not families:
        return [search["q"]] if search.get("q") else [None]
    groups, current = [], []
    for term in dict.fromkeys(families):
        candidate = current + [term]
        if current and len("(" + ",".join(candidate) + ")") > max_chars:
            groups.append(current)
            candidate = [term]
        current = candidate
    if current:
        groups.append(current)
    return ["(" + ",".join(g) + ")" if len(g) > 1 else g[0] for g in groups]


COVERAGE_STATES = ("complete", "partial", "failed")


def run_search(search, report, search_listings, budget=None):
    """
    Run every query group of one search, paging each through the search's window, and merge the
    results by item number. Fills report with totals for the whole search and one entry per query
    under report["queries"]. budget: {"pages": n} shared by the whole scan; when it runs out, the
    remaining groups are skipped and the search reports partial coverage.
    Returns (listings, errors). listings is None when no group returned anything and one failed.
    """
    groups = query_groups(search)
    max_pages = search.get("max_pages", config.SCAN_MAX_PAGES_PER_QUERY if search.get("paginate") else None)
    report.update(category_id=search.get("category_id"), age_hours=search.get("age_hours"),
                  families=list(search.get("families") or []), query_count=len(groups), queries=[],
                  pages=0, fetched=0, total=0, invalid_listings=0, date_unknown=0, warnings=[],
                  stop_reason="", coverage_notes=[], complete=False, coverage="failed")
    merged, seen, errors, failed = [], set(), [], 0
    for q in groups:
        if budget is not None and budget["pages"] <= 0:
            report["queries"].append({"q": q, "skipped": True, "complete": False, "stop_reason": "scan_page_budget"})
            report["coverage_notes"].append(f"Skipped {q or 'the search'}: the scan's page budget "
                                            f"({config.SCAN_PAGE_BUDGET}) ran out.")
            continue
        sub = {}
        kwargs = {"age_hours": search.get("age_hours"), "paginate": search.get("paginate", False), "report": sub}
        for opt in ("min_price", "max_price", "limit"):
            if search.get(opt) is not None:
                kwargs[opt] = search[opt]
        if q:
            kwargs["q"] = q
        if search.get("paginate"):
            limits = [p for p in (max_pages, budget["pages"] if budget is not None else None) if p is not None]
            kwargs["max_pages"] = min(limits) if limits else None
            kwargs["budget_reserve"] = config.SCAN_BUDGET_RESERVE
        try:
            found = search_listings(search["category_id"], **kwargs)
        except Exception as e:
            failed += 1
            report["queries"].append({"q": q, "error": str(e), "complete": False, "stop_reason": "api_error"})
            label = f" ({q})" if len(groups) > 1 else ""
            errors.append(f"{search['name']} search failed{label}: {e}")
            continue
        if budget is not None:
            budget["pages"] -= sub.get("pages", 1) or 1
        report["queries"].append({k: sub.get(k) for k in ("q", "pages", "fetched", "total", "complete",
                                                          "stop_reason", "coverage_note")} | {"q": q})
        for key in ("pages", "fetched", "total", "invalid_listings", "date_unknown"):
            report[key] += sub.get(key) or 0
        for key in ("since", "through"):
            if sub.get(key):
                report[key] = sub[key]
        for warning in sub.get("warnings") or []:
            if warning not in report["warnings"]:
                report["warnings"].append(warning)
        if sub.get("coverage_note"):
            report["coverage_notes"].append(f"{q}: {sub['coverage_note']}" if q else sub["coverage_note"])
        for listing in found or []:
            key = listing.get("item_id")
            if key and key in seen:
                continue  # the same listing matched two family groups
            if key:
                seen.add(key)
            merged.append(listing)
    queries = report["queries"]
    report["complete"] = bool(queries) and all(qr.get("complete") for qr in queries)
    report["stop_reason"] = next((qr.get("stop_reason") for qr in queries if qr.get("stop_reason")), "")
    ran = [qr for qr in queries if not qr.get("skipped") and not qr.get("error")]
    report["coverage"] = "complete" if report["complete"] else "partial" if ran else "failed"
    report["listings"] = len(merged)
    if failed and not ran:
        return None, errors
    return merged, errors


def count_models(report, results):
    """Per search: how many listings named each model, and how many were below the gaming minimums."""
    models = {}
    below = 0
    for item in results:
        for p in item.get("parts") or []:
            models[p["model"]] = models.get(p["model"], 0) + 1
        below += item.get("meets_min_spec") is False
    report["models_identified"] = len(models)
    report["listings_by_model"] = dict(sorted(models.items(), key=lambda kv: (-kv[1], kv[0]))[:50])
    report["below_min_spec"] = below


def scan_all(reports=None, previous_listings=None, searches=None):
    """Run every search in searches (default config.SEARCHES). Returns (scored listings sorted by profit, error messages).
    When previous_listings is provided, unchanged active listings (same search, item_id, price,
    shipping) reuse their cached scored record instead of re-fetching details and re-scoring,
    while ended/sold listings that no longer appear in active search results are dropped."""
    from concurrent.futures import ThreadPoolExecutor
    from ebay_api import get_details, save_details_cache, search_listings  # here so tests run without API keys

    prev_index = {}
    for prev in (previous_listings or []):
        iid = prev.get("item_id")
        if iid:
            prev_index[(prev.get("search"), iid)] = prev

    scored, errors = [], []
    reports = reports if reports is not None else []
    active_searches = config.SEARCHES if searches is None else searches
    import threading
    budget_lock = threading.Lock()
    budget = {"pages": config.SCAN_PAGE_BUDGET}

    def _run_one(search):
        report = {"name": search["name"], "excluded_ddr3": 0, "details_failed": 0, "reused": 0}
        local_scored, local_errors = [], []
        with budget_lock:
            local_budget = {"pages": budget["pages"]}
        listings, search_errors = run_search(search, report, search_listings, local_budget)
        with budget_lock:
            spent = max(0, report.get("pages", 0))
            budget["pages"] = max(0, budget["pages"] - spent)
        local_errors.extend(search_errors)
        if listings is None:
            return report, local_scored, local_errors

        def exclude_old_combo(listing):
            is_combo = bool(search.get("combo")) or "combo" in str(search.get("name") or "").lower()
            combo = is_combo or BUNDLE.search(listing["title"])
            excluded = bool(combo and ddr3_combo(listing))
            report["excluded_ddr3"] += int(excluded)
            return excluded

        # Skip obvious DDR3 platforms before spending a detail API request.
        listings = [listing for listing in listings if not exclude_old_combo(listing)]

        # Reuse unchanged listings from the previous scan (skips detail calls and re-scoring).
        fresh_listings = []
        for listing in listings:
            iid = listing.get("item_id")
            prev = prev_index.get((search["name"], iid)) if iid else None
            if (prev is not None
                    and prev.get("price") == listing.get("price")
                    and prev.get("shipping_unknown") == (listing.get("shipping") is None)
                    and prev.get("shipping") == (listing.get("shipping") or 0.0)
                    and prev.get("title") == listing.get("title")):
                reused = {
                    **prev,
                    "post_date": listing.get("post_date", prev.get("post_date", "")),
                    "image_url": listing.get("image_url") or prev.get("image_url", ""),
                    "best_offer": listing.get("best_offer", prev.get("best_offer", False)),
                }
                local_scored.append(reused)
                report["reused"] += 1
            else:
                fresh_listings.append(listing)

        if search.get("details") and fresh_listings:
            # Read the description too, 8 listings at a time. Titles often leave out the RAM or GPU.
            with ThreadPoolExecutor(max_workers=8) as pool:
                details = pool.map(lambda l: get_details(l["item_id"]) if l.get("item_id") else {}, fresh_listings)
                fresh_listings = [{**l, **d} for l, d in zip(fresh_listings, details)]
            report["details_failed"] = sum(not (l.get("specifics") or l.get("description")) for l in fresh_listings)
            fresh_listings = [listing for listing in fresh_listings if not exclude_old_combo(listing)]
        report["analyzed"] = report["reused"] + len(fresh_listings)
        local_errors.extend(f"{search['name']}: {warning}" for warning in report.get("warnings", []))
        for listing in fresh_listings:
            result = score_listing(listing, search)
            if search.get("details") and not (listing.get("specifics") or listing.get("description")):
                result["flags"].append("Item details unavailable. Parts and memory type checked from title only.")
                result["confidence"] = "low"
            local_scored.append(result)
        count_models(report, local_scored)
        return report, local_scored, local_errors

    if len(active_searches) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(active_searches))) as pool:
            search_results = list(pool.map(_run_one, active_searches))
    else:
        search_results = [_run_one(s) for s in active_searches]
    for report, local_scored, local_errors in search_results:
        reports.append(report)
        scored.extend(local_scored)
        errors.extend(local_errors)
    save_details_cache()
    scored.sort(key=lambda d: d["profit"], reverse=True)
    # Stage 2: strict active BIN verification for candidate deals and unseen modern parts
    # so 1-sold outliers, stale chipset averages, and inflated RAM rows are capped against
    # real current Buy-It-Now floors.
    if config.ACTIVE_BIN_ENABLED:
        import active_bin
        if active_bin._can_call_live_ebay():
            to_verify = []
            seen_models = set()
            for item in scored:
                if item.get("meets_min_spec") is False:
                    continue
                has_unpriced = item.get("flip_ready") and any(
                    p.get("kind") == "no data" and p.get("part") in ("mobo", "cpu", "gpu", "ram")
                    for p in item.get("parts") or []
                )
                if item["profit"] < 0 and not has_unpriced:
                    continue
                for p in item["parts"]:
                    key = (p["part"], p["model"])
                    if p["part"] in ("mobo", "cpu", "gpu", "ram") and key not in seen_models and "unknown" not in p["model"]:
                        if not active_bin.is_cached_or_missed(p["part"], p["model"]):
                            seen_models.add(key)
                            to_verify.append(key)
                            if len(to_verify) >= config.ACTIVE_BIN_MAX_LIVE_PER_SCAN:
                                break
                if len(to_verify) >= config.ACTIVE_BIN_MAX_LIVE_PER_SCAN:
                    break
            if to_verify:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    list(pool.map(lambda k: active_bin.fetch_active_bin(k[0], k[1]), to_verify))
                # Re-score listings whose parts now have fresh active BIN caps or values.
                for item in scored:
                    updated = False
                    for p in item["parts"]:
                        new_price = lookup(p["part"], p["model"])
                        if new_price and new_price["kind"] == "active_bin":
                            qty = max(1, int(p.get("quantity") or 1))
                            new_val = round(new_price["value"] * qty, 2)
                            if new_val != p["value"] or p.get("kind") != "active_bin":
                                p.pop("raw_value", None)
                                p["value"] = new_val
                                p["sales"] = new_price["sales"]
                                p["confidence"] = new_price["confidence"]
                                p["kind"] = "active_bin"
                                p["priced_as"] = new_price["priced_as"]
                                updated = True
                    if updated:
                        apply_mobo_build_cap(item["parts"], item["flags"])
                        parts_value = round(sum(p["value"] for p in item["parts"]), 2)
                        total_cost = round(item["price"] + item["shipping"] + item["tax"], 2)
                        item["parts_value"] = parts_value
                        item["profit"] = round(parts_value - total_cost, 2)
                        item["margin"] = round(item["profit"] / parts_value * 100) if parts_value > 0 else 0
                        item["spread_is_deal"] = item["profit"] >= config.MIN_PROFIT
                        has_risk_flag = any(
                            "unknown" in f.lower() or "damaged" in f.lower() or "not working" in f.lower()
                            or "untested" in f.lower() or "lot of" in f.lower() or "unavailable" in f.lower()
                            for f in item.get("flags") or []
                        )
                        low = (
                            not item["parts"]
                            or bool(item.get("missing"))
                            or bool(item.get("shipping_unknown"))
                            or has_risk_flag
                            or any(p["confidence"] != "high" for p in item["parts"])
                        )
                        item["confidence"] = "low" if low else "high"
                        import local_flip
                        lf = local_flip.estimate_local_flip(item, item["parts"], extras=item.get("extras"))
                        item["local_flip"] = lf
                        item["local_profit"] = lf["local_profit"]
                        item["local_roi_pct"] = lf["local_roi_pct"]
                        item["is_local_deal"] = lf["is_local_deal"]
                scored.sort(key=lambda d: d["profit"], reverse=True)
    # Deduplicate by item_id across searches, keeping the record with more identified parts.
    deduped = []
    seen_ids = {}
    for item in scored:
        iid = item.get("item_id")
        if not iid:
            deduped.append(item)
            continue
        if iid not in seen_ids:
            seen_ids[iid] = len(deduped)
            deduped.append(item)
        else:
            existing = deduped[seen_ids[iid]]
            if len(item.get("parts") or []) > len(existing.get("parts") or []):
                deduped[seen_ids[iid]] = item
    qualify_deals(deduped, {s["name"]: s for s in active_searches}, get_details)
    return deduped, errors


def qualify_deals(listings, searches_by_name, get_details, now=None):
    """
    The final deal decision, after repricing and deduplication. Candidates blocked only by unread
    condition evidence get their description fetched in parallel (bounded by config.DEAL_DETAIL_FETCH_LIMIT
    and the daily API budget), are re-scored with it, and are decided again. Every listing ends with a fresh
    deal_decision and is_deal.
    """
    from concurrent.futures import ThreadPoolExecutor
    import deal_decision
    from ebay_api import budget_exhausted
    to_fetch = []
    search_for = []
    for i, item in enumerate(listings):
        search = searches_by_name.get(item.get("search")) or {"name": item.get("search") or "", "parts": [], "required": []}
        search_for.append(search)
        decision = deal_decision.decide(item, search, now=now)
        if (deal_decision.needs_details(decision) and item.get("item_id")
                and len(to_fetch) < config.DEAL_DETAIL_FETCH_LIMIT
                and not budget_exhausted(reserve=config.DEAL_DETAIL_BUDGET_RESERVE)):
            to_fetch.append((i, item, search))
    if to_fetch:
        if len(to_fetch) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(to_fetch))) as pool:
                fetched_details = list(pool.map(lambda t: get_details(t[1]["item_id"]) or {}, to_fetch))
        else:
            fetched_details = [get_details(to_fetch[0][1]["item_id"]) or {}]
        for (i, item, search), details in zip(to_fetch, fetched_details):
            if details.get("specifics") or details.get("description") or details.get("condition_description"):
                raw = {k: v for k, v in item.items() if k not in SCORED_KEYS}
                listings[i] = score_listing({**raw, **details}, search)
    for i, item in enumerate(listings):
        deal_decision.apply(item, search_for[i], now=now)
    return listings


# Keys with_totals() computes. Removed before a listing is scored again with its details.
SCORED_KEYS = {"search", "parts", "missing", "extras", "parts_value", "tax", "profit", "spread_is_deal", "is_deal",
               "confidence", "flip_ready", "flip_note", "meets_min_spec", "min_spec_note", "flags", "local_flip",
               "local_profit", "local_roi_pct", "is_local_deal", "deal_decision", "margin"}


def scan_fast_lane(reports=None, previous_listings=None):
    """Quick 1-2 minute snipe scan over config.FAST_LANE_SEARCHES (no slow detail calls)."""
    return scan_all(reports=reports, previous_listings=previous_listings, searches=config.FAST_LANE_SEARCHES)


def print_deal(d):
    mark = "  [LOW CONFIDENCE]" if d["confidence"] == "low" else ""
    print(f"${d['profit']:>8.2f} profit  [{d['search']}]{mark}")
    print(f"    {d['title']}")
    for p in d["parts"]:
        how = p["kind"] if p["priced_as"] in (None, p["model"]) else f"fallback '{p['priced_as']}'"
        print(f"    {p['name']:<12} {p['model']:<36} ${p['value']:>8.2f}  "
              f"{p['sales']} sales, {p['confidence']}, {how}")
    print(f"    parts value ${d['parts_value']:.2f} - (price ${d['price']:.2f} + shipping ${d['shipping']:.2f}"
          f" + tax ${d['tax']:.2f}) = ${d['profit']:.2f}")
    for f in d["flags"]:
        print(f"    ! {f}")
    print()


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    results, errs = scan_all()
    for e in errs:
        print("ERROR:", e)
    deals = [d for d in results if d["is_deal"]]
    print(f"{len(results)} listings scanned, {len(deals)} qualify at {config.DEAL_MIN_DISCOUNT_PCT}%+ below market\n")
    for d in deals:
        print_deal(d)
