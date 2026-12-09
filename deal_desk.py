"""Decision evidence for the desk, using the scanner's existing part vocabulary."""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from scanner import BUNDLE, PART_NAMES, find_part, part_detail_lines, part_excluded, score_listing


def listing_url(value):
    if value == "" or value is None:
        return ""
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Listing link must be a URL under 2,048 characters.")
    try:
        parsed = urlsplit(value.strip())
        host = (parsed.hostname or "").lower()
        valid = parsed.scheme == "https" and not parsed.username and not parsed.password
        valid = valid and (host in ("facebook.com", "www.facebook.com", "m.facebook.com", "fb.com")
                           or host == "ebay.com" or host.endswith(".ebay.com"))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Use an https Facebook Marketplace or eBay listing link.")
    return value.strip()


def analyze(listing, kind):
    search = {"name": "Desk", "parts": list(PART_NAMES) if kind == "pc" else ["gpu"],
              "required": list(PART_NAMES) if kind == "pc" else ["gpu"]}
    scored = score_listing({**listing, "kind": kind}, search)
    lines = [("title", listing["title"])]
    lines += [("item specifics", line) for line in listing.get("specifics", [])]
    lines += [("description", line) for line in listing.get("description", [])]
    parts = []
    unknowns = []
    for key in search["parts"]:
        row = next((p for p in scored["parts"] if p["part"] == key), None)
        candidates = []
        evidence = []
        problems = []
        excluded = part_excluded(key, listing)
        admitted = [("title", listing["title"])]
        for source_key, source_name in (("specifics", "item specifics"), ("description", "description")):
            admitted += [(source_name, line) for line in part_detail_lines(key, listing, source_key, bool(BUNDLE.search(listing["title"])))]
        for source, line in admitted:
            # Inspect each GPU mention: the legacy extractor picks only the first on a line.
            texts = [line]
            if key == "gpu":
                mentions = list(re.finditer(r"\b(?:RTX|GTX|RX|Arc)\s*-?\s*[AB]?\d{3,4}(?:\s*(?:Ti|Super|XTX|XT|GRE))*", line, re.I))
                if len(mentions) > 1:
                    texts = [line[m.start():mentions[i + 1].start() if i + 1 < len(mentions) else len(line)]
                             for i, m in enumerate(mentions)]
            for text in texts:
                model, problem = find_part(key, text)
                if problem:
                    problems.append(problem)
                if model:
                    candidates.append(model)
                    evidence.append({"source": source, "text": line})
            aliases = {"gpu": "gpu|graphics card|video card", "cpu": "cpu|processor",
                       "mobo": "motherboard|mobo", "ram": "ram|memory"}[key]
            absent_before = r"\b(?:no|without|not included|missing)\s+(?:the\s+)?(?:" + aliases + r")\b(?!\s*(?:cooler|fan|heatsink|heat sink))"
            absent_after = r"\b(?:" + aliases + r")\s+(?:is\s+)?(?:not included|missing|removed|not supplied)\b"
            if re.search(absent_before + "|" + absent_after, line, re.I):
                excluded = True
        distinct = set(m.replace(" (VRAM unknown)", "") for m in candidates)
        # A more precise variant may agree with a family, but two named capacities do not.
        conflict = any(not (a == b or a.startswith(b + " ") or b.startswith(a + " "))
                       for a in distinct for b in distinct)
        model = row["model"] if row else None
        status = "stated"
        if key == "gpu" and model and (capacity := re.search(r"\b(\d+)GB$", model)):
            memory_mentions = [m for _, line in lines for m in re.finditer(
                r"\b" + capacity[1] + r"\s*GB\b(?!\s*(?:DDR[2-5]|RAM|memory|SSD|HDD|storage|NVMe)\b)", line, re.I)]
            if not memory_mentions:
                model = re.sub(r" \d+GB$", " (VRAM unknown)", model)
        if excluded:
            model, status = None, "Excluded or conflicting inclusion"
        elif conflict or problems:
            model, status = None, "Conflicting models"
        elif not model:
            status = "Not identified"
        elif "unknown" in model.lower() or (key == "mobo" and len(model.split()) == 1):
            status = "Incomplete model"
        elif key == "ram":
            kit_stated = bool(re.search(r"\d\s*[x×]\s*\d+\s*GB", " ".join(e["text"] for e in evidence), re.I))
            status = "Kit specification stated; SKU unverified" if kit_stated else "Capacity/type only; verify kit and model"
        decision_ready = status == "stated" or status == "Kit specification stated; SKU unverified"
        if not decision_ready:
            unknowns.append(key)
        parts.append({"part": key, "name": PART_NAMES[key], "model": model, "status": status,
                      "evidence": evidence[:6], "reference": row if row and model == row["model"] else None})

    questions = []
    if "cpu" in unknowns:
        questions.append("What is the full CPU model, including its number and suffix? A CPU-Z screenshot would help.")
    if "gpu" in unknowns:
        questions.append("What is the exact graphics card model and VRAM capacity? Please send GPU-Z and card-label photos.")
    else:
        questions.append("Could you send the graphics card's maker/model label and a GPU-Z screenshot to confirm the variant?")
    if kind == "gpu":
        questions.append("Any known faults or repairs, and can the card run the test at stock settings?")
    if kind == "pc":
        if "mobo" in unknowns or "ram" in unknowns:
            questions.append("Could you confirm the motherboard model and RAM capacity, DDR type and stick layout?")
        questions.append("What are the PSU model/wattage and storage models/capacities? Any repairs or known faults?")
    questions.append("Can we see a cold boot and a short load test before payment, including temperatures and any errors?")

    gpu = next((p["model"] for p in parts if p["part"] == "gpu" and p["model"]), None)
    checklist = [
        ("meet", "Confirm a public meetup with power for testing. Agree on time and testing before payment."),
        ("identity", "Match the physical serial/model label to the listing and the seller's evidence."),
        ("inspect", "Inspect connectors, PCB, corrosion, missing screws and fan noise before powering on."),
        ("gpuz", f"Open GPU-Z. Match {gpu or 'the GPU model and VRAM'} to the label; check device ID and memory capacity."),
        ("load", "With permission, run a short 3D load and VRAM error test. Record temperatures, artifacts, crashes and fan behavior. Stop on instability."),
        ("outputs", "Test the display outputs you will use. Check for dropouts at your intended resolution."),
    ]
    if gpu and "RTX 3060" in gpu:
        checklist.insert(4, ("variant", "RTX 3060: distinguish 8GB and 12GB variants in GPU-Z. Match the memory bus and power connector to the exact board maker's specification."))
    if gpu and re.search(r"RTX 30[789]0", gpu):
        checklist.insert(4, ("variant", f"{gpu}: log memory junction temperature if the card exposes it. Compare with the exact board maker's limits; stop if unstable."))
    if kind == "pc":
        checklist += [
            ("boot", "Cold boot the PC. Match CPU-Z CPU, motherboard and memory tabs to the agreed specification."),
            ("storage", "Read drive SMART health and capacity. Check for drive errors, BIOS locks and account locks."),
            ("pc-load", "Run a CPU load and memory test with permission. Check cooling, restarts, USB, network and audio."),
            ("psu", "Read the PSU label without opening it. Check its connectors, wattage and any OEM restrictions."),
        ]
    checklist += [("receipt", "Record the final agreed price and serials. Pay only after your checks; a short test does not guarantee long-term reliability.")]
    compatibility = ([
        "Exact card dimensions and slot width versus your case clearance.",
        "Your PSU model, capacity and native power connectors versus the exact card maker's requirements.",
        "Motherboard slot, firmware/OEM restrictions, display outputs and monitor connections.",
    ] if kind == "gpu" else [
        "CPU socket and motherboard BIOS support for any planned CPU upgrade.",
        "RAM DDR type, available slots and supported capacity for any planned memory upgrade.",
        "PSU connectors/capacity, case clearance and OEM restrictions for any planned GPU upgrade.",
    ])
    return {"evidence_version": 2, "listing": scored, "parts": parts, "unknowns": unknowns, "questions": questions,
            "shipping_unknown": listing.get("shipping") is None,
            "checklist": [{"id": key, "text": text} for key, text in checklist],
            "compatibility": compatibility,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "reference_note": "Legacy prices.csv reference. Sale dates and individual source URLs were not retained. Used condition per repository documentation; not fresh sold comps."}
