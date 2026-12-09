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
SEARCHES = [
    {"name": "GPU", "category_id": "27386",
     "q": "(rtx 3060,rtx 3060 ti,rtx 3070,rtx 3080,rtx 4060,rtx 4070,rx 6600,rx 6700 xt,rx 6800,rx 7700 xt,rx 7800 xt)",
     "max_price": 750, "limit": 100,
     "parts": ["gpu"], "required": ["gpu"]},
    {"name": "Combo", "category_id": "131511", "combo": True,
     "q": "(ryzen,b450,b550,x570,b650,i5-12,i5-13,i5-14,i7-12,i7-13,b660,b760,z690,z790)",
     "max_price": 650,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"], "details": True,
     "age_hours": 30 * 24, "paginate": True},
    {"name": "CPU", "category_id": "164",
     "q": "(ryzen 5 5600,ryzen 7 5700x,ryzen 7 5800x,ryzen 5 7600,ryzen 7 7700,ryzen 7 7800x3d,i5-12400,i5-12600k,i5-13400,i5-13600k,i7-12700k)",
     "max_price": 400, "limit": 100,
     "parts": ["cpu"], "required": ["cpu"]},
    {"name": "Motherboard", "category_id": "1244",
     "q": "(b450,b550,x570,b650,b660,b760,z690,z790)",
     "max_price": 160, "limit": 100,
     "parts": ["mobo"], "required": ["mobo"]},
    {"name": "RAM", "category_id": "170083",
     "q": "(ddr4 16gb,ddr4 32gb,ddr5 32gb)",
     "max_price": 120, "limit": 100,
     "parts": ["ram"], "required": ["ram"]},
    {"name": "Desktop", "category_id": "179",
     "q": "(rtx 3060,rtx 3070,rtx 4060,rtx 4070,rx 6600,rx 6700)",
     "max_price": 950,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo", "ram"], "details": True},
]

# Fast-lane sniping queries: run every 1-2 minutes (low API cost, no slow detail calls)
# to catch newly listed underpriced gaming GPUs, modern combos, boards, and RAM immediately.
FAST_LANE_SEARCHES = [
    {"name": "Fast GPU", "category_id": "27386",
     "q": "(rtx 3060,rtx 3060 ti,rtx 3070,rtx 3080,rtx 4060,rtx 4070,rx 6600,rx 6700 xt,rx 6800,rx 7700 xt,rx 7800 xt)",
     "max_price": 650, "age_hours": 2, "limit": 50,
     "parts": ["gpu"], "required": ["gpu"]},
    {"name": "Fast Combo", "category_id": "131511", "combo": True,
     "q": "(ryzen 5,ryzen 7,b450,b550,b650,i5-12400,i5-12600k,i5-13400,i5-13600k,b660,b760)",
     "max_price": 500, "age_hours": 2, "limit": 50,
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"]},
    {"name": "Fast Mobo", "category_id": "1244",
     "q": "(b450,b550,b650,b660,b760,z690)",
     "max_price": 140, "age_hours": 2, "limit": 50,
     "parts": ["mobo"], "required": ["mobo"]},
    {"name": "Fast RAM", "category_id": "170083",
     "q": "(ddr4 16gb,ddr4 32gb,ddr5 32gb)",
     "max_price": 100, "age_hours": 2, "limit": 50,
     "parts": ["ram"], "required": ["ram"]},
]

EBAY_DAILY_CALL_BUDGET = 4500  # soft safety cap below eBay Browse API's 5,000/day limit

LISTINGS_PER_SEARCH = 50       # newest N listings per search (Browse API max is 200)
COMBO_PAGE_SIZE = 200          # page through the entire 30-day combo search
MAX_LISTING_AGE_HOURS = 4      # ignore listings older than this
ITEM_LOCATION_COUNTRY = "US"   # only listings shipping from this country
BUYER_ZIP = "32607"            # your ZIP code, so eBay returns real shipping costs ("" to turn off)
SCAN_CACHE_SECONDS = 90        # reuse a scan this long; the Refresh button skips it

# Preserve the historical data, but withhold disputed values from buying decisions.
PRICE_REVIEWS = {
    ("gpu", "RTX 4090"): "RTX 4090 reference withheld: the legacy $3,062.19 median is unverified for current resale. "
                         "Enter a verified resale estimate in the deal desk.",
}

# --- Strict Active Buy-It-Now (BIN) Pricing Algorithm ---
# Uses the official eBay Browse API to fetch active used Buy-It-Now listings,
# filters out junk/combos/mismatches, trims the bottom outlier, and applies a
# conservative discount so scanner estimates stay safe and strict.
ACTIVE_BIN_ENABLED = True
ACTIVE_BIN_DISCOUNT = 0.15       # 15% discount below the clean active BIN floor
ACTIVE_BIN_MIN_COMPS = 3         # require at least 3 clean active BIN comps
ACTIVE_BIN_TOP_N = 6             # use the lowest N clean BIN listings for the floor
ACTIVE_BIN_TTL_DAYS = 7          # cache each model's BIN estimate for 7 days
ACTIVE_BIN_MAX_LIVE_PER_SCAN = 25  # cap live Browse API lookups per scan run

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
