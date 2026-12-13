"""
Settings for the deal scanner. Change numbers here, not in the code.
Secrets (API keys, passwords) do NOT go here. They go in .env.
"""

# --- Money ---
# You resell locally, so there are no eBay selling fees.
# The only extra cost is the sales tax you pay when you buy.
SALES_TAX_RATE = 0.075     # 7.5%
TAX_ON_SHIPPING = True     # True: tax = rate x (price + shipping). False: tax = rate x price.
MIN_PROFIT = 20.00         # a listing needs at least this much part-out profit to count as a deal
MIN_LOCAL_FLIP_PROFIT = 120.00  # target net profit on a completed local gaming PC build
MAX_HIGH_CONF_LOSS = -10.00     # hide high-confidence listings with net profit at or below this by default

# --- What to search on eBay ---
# Each search is one Browse API call.
#   parts:    which parts to look for in the listing title
#   required: parts every listing of this type should have. If one can't be
#             identified it counts as $0 and the deal gets a warning flag.
#   details:  also read each listing's item specifics and description, like the
#             evaluate page does. Costs 1 extra API call per new listing (cached
#             for 12 hours in data/details_cache.json, so refreshes are nearly free).
# A search with one part (CPU, GPU) still prices every part of a bundle listed in it.
#
# Run `python check_categories.py` to confirm these category IDs with eBay's
# Taxonomy API. See the TO-DO file.
# Component searches list model FAMILIES, not single models. A broad family word ("rtx", "ryzen", "ddr5")
# also matches new models when they launch, so the list doesn't go stale. Listings below
# GAMING_MIN_SPEC are dropped locally after the parts are identified. The scanner packs each
# "families" list into query groups of at most SEARCH_QUERY_MAX_CHARS characters, runs every group,
# and pages each one through its whole time window (see SCAN_* limits below).
#   families: OR-terms for this search. Use "q" instead for one hand-written query.
#   age_hours: the window. paginate: page through the whole window instead of the newest page.
# There is no max_price on the component searches: an expensive card can still be a discounted one.
SEARCHES = [
    {"name": "GPU", "category_id": "27386",
     # Brand words, not model numbers, so a new series (RTX 60, RX 10000, Arc C) is found on launch day.
     "families": ["rtx", "gtx", "rx", "radeon", "arc", "vega"],
     "age_hours": 48, "paginate": True,
     "parts": ["gpu"], "required": ["gpu"]},
    {"name": "Combo", "category_id": "131511", "combo": True,
     "q": "(ryzen,b450,b550,x570,b650,i5-12,i5-13,i5-14,i7-12,i7-13,b660,b760,z690,z790)",
     "max_price": 650,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"], "details": True,
     "age_hours": 30 * 24, "paginate": True, "max_pages": 50},  # 50 x 200 = eBay's 10,000-result cap
    {"name": "CPU", "category_id": "164",
     "families": ["ryzen", "i3", "i5", "i7", "i9", "core ultra"],
     "age_hours": 48, "paginate": True,
     "parts": ["cpu"], "required": ["cpu"]},
    {"name": "Motherboard", "category_id": "1244",
     # No keywords: the whole category, paged through the window. Board titles spell chipsets too many
     # ways for a word list ("B650E", "X870E", "B550I", "AX370", "H370M"), and a missed spelling is a
     # missed family. Old and server boards are dropped locally by GAMING_MIN_SPEC.
     "age_hours": 48, "paginate": True,
     "parts": ["mobo"], "required": ["mobo"]},
    {"name": "RAM", "category_id": "170083",
     "families": ["ddr4", "ddr5"],
     "age_hours": 48, "paginate": True,
     "parts": ["ram"], "required": ["ram"]},
    {"name": "Desktop", "category_id": "179",
     "q": "(rtx 3060,rtx 3070,rtx 4060,rtx 4070,rx 6600,rx 6700)",
     "max_price": 950,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo", "ram"], "details": True},
]

# Fast-lane sniping queries: run every 1-2 minutes (low API cost, no slow detail calls)
# to catch newly listed underpriced gaming GPUs, modern combos, boards, and RAM immediately.
# One broad query per search and at most FAST_LANE_MAX_PAGES pages, so a cycle costs about 4 calls.
# A search that hits the page cap reports partial coverage instead of claiming it saw everything.
FAST_LANE_SEARCHES = [
    {"name": "Fast GPU", "category_id": "27386",
     "q": "(rtx,gtx,rx,arc,radeon,vega)",
     "age_hours": 2, "paginate": True, "max_pages": 1,
     "parts": ["gpu"], "required": ["gpu"]},
    {"name": "Fast Combo", "category_id": "131511", "combo": True,
     "q": "(ryzen 5,ryzen 7,b450,b550,b650,i5-12400,i5-12600k,i5-13400,i5-13600k,b660,b760)",
     "max_price": 500, "age_hours": 2, "limit": 50,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"]},
    {"name": "Fast Mobo", "category_id": "1244",
     "age_hours": 2, "paginate": True, "max_pages": 1,  # whole category, see "Motherboard" above
     "parts": ["mobo"], "required": ["mobo"]},
    {"name": "Fast RAM", "category_id": "170083",
     "q": "(ddr4,ddr5)",
     "age_hours": 2, "paginate": True, "max_pages": 1,
     "parts": ["ram"], "required": ["ram"]},
]

# --- Search coverage limits ---
SEARCH_QUERY_MAX_CHARS = 100   # longest q sent to the Browse API; longer family lists are split into groups
SCAN_MAX_PAGES_PER_QUERY = 10  # pages (of COMBO_PAGE_SIZE listings) per query group before it stops as partial
SCAN_PAGE_BUDGET = 150         # pages across one whole scan; searches after it runs out report partial coverage
SCAN_BUDGET_RESERVE = 200      # stop paging when fewer than this many daily API calls remain

# --- Gaming hardware minimums (scanner.meets_min_flip_spec, enforced by the deal decision) ---
# A listing whose identified part is below these is never a deal, however cheap it is.
GAMING_MIN_SPEC = {
    # Intel Core: generation -> weakest accepted model from that generation on. A higher tier
    # (i7 over i5) from the same band passes. Generations below the lowest key are rejected,
    # which keeps out old platforms like the i3-3220 and i7-4790.
    "intel_cpu_floors": {8: "i7-8700", 10: "i5-10400", 12: "i3-12100"},
    "intel_cpu_allow": ["i7-8086K"],
    "core_ultra_min_tier": 5,
    # Ryzen: tier and model number both at least these (Ryzen 5 2600 / Ryzen 7 2700 and newer).
    "ryzen_min_tier": 5,
    "ryzen_min_number": 2600,
    # NVIDIA: series (first two digits) -> lowest accepted model number. Series older than the
    # lowest key are rejected. A series newer than the newest key needs the same tier as it (xx50).
    "nvidia_gpu_floors": {10: 1070, 16: 1660, 20: 2060, 30: 3050, 40: 4060, 50: 5050},
    # AMD Radeon RX: series (first digit) -> lowest accepted model. Three-digit RX cards are rejected.
    "amd_gpu_floors": {5: "RX 5600 XT", 6: "RX 6600", 7: "RX 7600", 9: "RX 9060"},
    "amd_vega_min": 56,
    # Intel Arc: series letter -> lowest accepted model number.
    "intel_gpu_floors": {"A": 580, "B": 570},
    # Motherboard chipsets too old for a gaming build. DDR3 boards are always rejected.
    "obsolete_board_chipsets": ["H110", "B150", "H170", "Z170", "Q150", "Q170", "B250", "H270", "Z270",
                                "Q250", "Q270", "A320", "X79", "X99", "X299", "X399", "TRX40"],
    # Desktop memory: DDR generation and total kit size. Laptop (SODIMM) and server (ECC RDIMM) memory
    # doesn't fit a gaming desktop board.
    "ram_min_ddr": 4,
    "ram_min_total_gb": 16,
}

EBAY_DAILY_CALL_BUDGET = 4500  # soft safety cap below eBay Browse API's 5,000/day limit

LISTINGS_PER_SEARCH = 50       # newest N listings per search (Browse API max is 200)
COMBO_PAGE_SIZE = 200          # page through the entire 30-day combo search
MAX_LISTING_AGE_HOURS = 48     # ignore listings older than this
ITEM_LOCATION_COUNTRY = "US"   # only listings shipping from this country
BUYER_ZIP = "32607"            # your ZIP code, so eBay returns real shipping costs ("" to turn off)
SCAN_CACHE_SECONDS = 300       # reuse a scan this long; the Refresh button skips it

# Preserve the historical data, but withhold disputed values from buying decisions.
PRICE_REVIEWS = {
    ("gpu", "RTX 4090"): "RTX 4090 reference withheld: the legacy $3,062.19 median is unverified for current resale. "
                         "Enter a verified resale estimate in the deal desk.",
}

# --- Deal decision (deal_decision.py) ---
# One rule decides is_deal for every surface: a used, working, exact desktop component whose
# delivered cost is at least DEAL_MIN_DISCOUNT_PCT below a credible, dated used sold median.
# Compared in integer cents: 100 * delivered <= (100 - pct) * market. Profit estimates never override it.
DEAL_MIN_DISCOUNT_PCT = 10
DEAL_COMPONENTS = ("gpu", "cpu", "mobo", "ram")   # exact variants only; whole PCs, lots and auctions stay in specialist tools
DEAL_CONDITION_IDS = ("3000",)                    # eBay "Used". New, open box and refurbished compare against other markets.
DEAL_DECISION_TTL_MINUTES = 30                    # recheck availability and price after this
DEAL_DETAIL_FETCH_LIMIT = 15                      # detail calls per scan to read condition evidence for candidates
DEAL_DETAIL_BUDGET_RESERVE = 300                  # skip those calls when fewer than this many daily calls remain

# Dated sold comparisons (market_comps.py, data/sold_comps.csv).
# While getting the MVP running, ALLOW_PRICES_CSV_FALLBACK lets data/prices.csv medians price variants
# that lack fresh 7-day sold comps or cached active BIN floors.
ALLOW_PRICES_CSV_FALLBACK = True
COMPS_WINDOW_DAYS = 30        # only sales this recent count
COMPS_MIN_SAMPLES = 8         # comparable sales needed inside the window
COMPS_RECENT_DAYS = 7         # at least one sale this recent
COMPS_MAX_IQR_PCT = 25        # suppress when the middle half spans more than this % of the median
COMPS_RECENT_MIN_SAMPLES = 3  # recent sales needed before their median can veto a discount
QUALIFIED_SALES_MIN_COUNT = 5     # qualified sold comps needed for the verified badge (and to trigger outlier trim)
QUALIFIED_SALES_LOW_PCT = 50      # cut sales more than 50% below median (0.5x) when raw sales >= 5
QUALIFIED_SALES_HIGH_PCT = 100    # cut sales more than 100% above median (2.0x) when raw sales >= 5

# --- Strict Active Buy-It-Now (BIN) Pricing Algorithm ---
# Uses the official eBay Browse API to fetch active used Buy-It-Now listings,
# filters out junk/combos/mismatches, trims the bottom outlier, and applies a
# conservative discount so scanner estimates stay safe and strict.
ACTIVE_BIN_ENABLED = True
ACTIVE_BIN_DISCOUNT = 0.15       # 15% discount below the clean active BIN floor
ACTIVE_BIN_MIN_COMPS = 3         # require at least 3 clean active BIN comps
ACTIVE_BIN_TOP_N = 6             # use the lowest N clean BIN listings for the floor
ACTIVE_BIN_TTL_DAYS = 7          # cache each model's BIN estimate for 7 days
ACTIVE_BIN_MAX_LIVE_PER_SCAN = 12  # cap live Browse API lookups per scan run

# --- Local-Build Motherboard Value Cap ---
# Old/rare motherboards (X99, Z370, H310I, etc.) often sell high on eBay due to
# replacement scarcity, not PC-build performance. Local PC buyers pay for the CPU/GPU,
# not a $200 vintage board paired with a $23 CPU.
MOBO_BUILD_CAP_ENABLED = True
MOBO_MAX_BUILD_VALUE = 110.00      # max value any motherboard contributes to a local PC build
MOBO_CPU_RATIO_CAP = 2.0           # in combos, cap board value at 2.0x the paired CPU's value
MOBO_MIN_WORKING_FLOOR = 50.00     # minimum floor for a working board when CPU is cheap

# --- Background Alerts & Local-Flip Auction Watchlist ---
ALERT_POLL_MINUTES = 2             # fast-lane background polling interval (minutes)
ALERT_MIN_PROFIT = 25.00           # minimum strict part-out spread to trigger an alert
ALERT_MIN_LOCAL_PROFIT = 140.00    # minimum projected local PC flip profit to trigger an alert
ALERT_MAX_PER_RUN = 10             # cap Discord pings per poll cycle
AUCTION_WINDOW_MINUTES = 90        # ending-soon auction window
AUCTION_ALERT_MINUTES = 45         # only ping auction alerts once close to closing
AUCTION_MIN_HEADROOM = 25.00       # require at least $25 under max_auction_bid to alert
AUCTION_POLL_EVERY_N = 3           # poll auctions every Nth fast-lane cycle to save API quota
FLIP_AUCTION_WATCHLIST = [
    {"name": "Auction GPU", "category_id": "27386",
     "keywords": "(rtx 3060,rtx 3060 ti,rtx 3070,rtx 4060,rx 6600,rx 6700 xt)",
     "parts": ["gpu"], "required": ["gpu"]},
    {"name": "Auction Combo", "category_id": "131511",
     "keywords": "(ryzen 5,ryzen 7,i5-12400,i5-12600k,b450,b550,b660)",
     "parts": ["cpu", "mobo", "ram"], "required": ["cpu", "mobo"]},
]
