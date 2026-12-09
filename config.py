"""
Settings for the deal scanner. Change numbers here, not in the code.
Secrets (API keys, passwords) do NOT go here. They go in .env.
"""

# --- Money ---
# You resell locally, so there are no eBay selling fees.
# The only extra cost is the sales tax you pay when you buy.
SALES_TAX_RATE = 0.075     # 7.5%
TAX_ON_SHIPPING = True     # True: tax = rate x (price + shipping). False: tax = rate x price.
MIN_PROFIT = 20.00         # a listing needs at least this much profit to count as a deal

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
    {"name": "CPU", "category_id": "164",
     "parts": ["cpu"], "required": ["cpu"]},
    {"name": "Combo", "category_id": "131511",
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo"], "details": True,
     "age_hours": 30 * 24, "paginate": True},
    {"name": "Desktop", "category_id": "179",
     "parts": ["cpu", "mobo", "ram", "gpu"], "required": ["cpu", "mobo", "ram"], "details": True},
    {"name": "GPU", "category_id": "27386",
     "parts": ["gpu"], "required": ["gpu"]},
]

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
