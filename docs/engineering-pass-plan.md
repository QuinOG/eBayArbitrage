# Engineering pass plan (30-day roadmap)

Branch: `engineering-pass` (branched from `main` at `2ebb08f`).

## North star

Remove friction between finding undervalued used PC parts and having tested parts ready on your workbench. Every feature must improve one of four measurable outcomes:

1. **Deal yield:** More legitimate, profitable gaming PC parts surfaced per day.
2. **Speed and quota efficiency:** Faster scans (< 3 seconds incremental) using fewer API calls.
3. **Accuracy:** Near-zero false positives (mislisted SODIMMs, hidden faults, bad comps) and tighter market valuations.
4. **Zero-friction operations:** Minimal clicks from alert to offer/purchase, delivery tracking, bench testing, and build profit calibration.

---

## Week 1 (Days 1 to 7): Deal yield, speed, and eBay core

Focus on the biggest bottlenecks visible in live scans today.

### 1.1 Calibrated condition and seller-trust gate (`deal_decision.py`, `ebay_api.py`)
- **Problem:** Live scans reject legitimate used deals for `working_evidence_missing` when sellers write short descriptions (for example, "Used, works great" or condition notes only) while mass liquidators paste boilerplate "fully tested" text onto mislisted items. Meanwhile, subtle faults like `*READ*` or "two absent SATA connectors" can slip past regex.
- **Changes:**
  - Pull seller feedback score, feedback percentage, and return policy from the eBay Browse API item response.
  - Expand `FAULT` detection (`*read*`, `absent`, `as pictured`, `dead slot`, `missing pin`, `artifact`, `for parts`).
  - Split condition verdicts into `verified_working` (explicit working claim + zero faults) and `return_protected_used` (Used `3000`, zero faults, seller >= 98% feedback with >= 50 feedback and returns accepted). Allow a toggleable setting so clean, return-protected used listings are not discarded blindly.
- **Verification:** Audit 100 live GPU, CPU, motherboard, and RAM listings before and after; confirm false rejections drop while fault rejection remains 100%.

### 1.2 Dedicated Best Offer sourcing lane (`scanner.py`, `deal_decision.py`, `static/assembly.js`)
- **Problem:** Currently a listing only surfaces if its asking price is already 10%+ below market. Many profitable flips are Best Offer listings priced at 95% to 120% of market that accept 20% to 30% below market.
- **Changes:**
  - Add a `best_offer_candidate` tier for clean, used, working `best_offer=True` listings priced up to 15% above market where a 25% to 30% below-market offer fits your build budget.
  - Keep strict Buy It Now deals first; show Best Offer targets in a dedicated filter/lane with pre-calculated primary and backup offer buttons.
- **Verification:** Unit tests for BIN vs Best Offer tier separation; live scan check confirming Best Offer candidates appear without polluting strict BIN alerts.

### 1.3 Incremental scanning and SQLite storage (`scanner.py`, `app.py`, `data/scanner.db`)
- **Problem:** Full scans re-fetch 48 hours of listings, rewrite a 19 MB `data/scan_cache.json`, and spend heavy API quota on the 30-day `Combo` search (`details=True`, up to 50 pages). `DEAL_DETAIL_FETCH_LIMIT = 15` also leaves candidates unchecked when volume spikes.
- **Changes:**
  - Decouple the 30-day `Combo` search from interactive component scans (run combos on a slower cadence or on demand).
  - Track high-water creation timestamps per search so incremental scans fetch only newly listed items (target: 5 to 8 API calls and < 3 seconds per refresh).
  - Replace `data/scan_cache.json` with SQLite (`data/scanner.db`) with indexed queries by part, eligibility, and freshness.
  - Prioritize detail fetches by highest projected discount/build need first, and raise detail throughput safely within daily budget.
- **Verification:** Benchmark wall-clock scan time and Browse API call count before and after; target >= 3x faster refresh and >= 50% lower API usage per hour.

---

## Week 2 (Days 8 to 14): Pricing truth and vision sanity gate

Replace temporary pricing fallbacks with durable, accurate valuations and eliminate visual mislistings.

### 2.1 Unified pricing engine (`market_comps.py`, `active_bin.py`, `prices.py`)
- **Problem:** `ALLOW_PRICES_CSV_FALLBACK` is an MVP bridge, `collect_sold.py` requires manual runs, and active BIN floors are only fetched opportunistically.
- **Changes:**
  - Consolidate sold comps, active BIN floors, and model metadata into SQLite (`data/market.db`).
  - Record daily active BIN floor snapshots for your top ~150 tracked gaming parts (within daily API budget) so every core gaming GPU, CPU, board, and RAM kit has fresh pricing even between manual sold-comp runs.
  - Compute weighted market value using recency decay + the `<15` median / `15 to 24` middle-3 / `25+` middle-5 rule, with automatic staleness badges and downward trend vetoes.
  - Add a one-command scheduled refresh (`python collect_sold.py --quick`) targeting only stale or high-priority models.
- **Verification:** Coverage report showing >= 90% of tracked gaming variants have fresh pricing (< 7 days old) without relying on legacy fallback rows.

### 2.2 Granular part pricing buckets (`data/sold_parser.py`, `scanner.py`)
- **Problem:** Generic RAM and motherboard buckets mix different value tiers (for example, bare OEM RAM vs RGB gaming kits, or budget Micro-ATX boards vs ATX Wi-Fi boards).
- **Changes:**
  - Separate motherboard fallback pricing by chipset + Wi-Fi/form-factor tier where sample counts support it.
  - Price gaming RAM kits separately from budget/bare sticks, and keep OEM/SODIMM/server exclusions enforced during both comp ingestion and live scanning.
- **Verification:** Backtest comp IQR (interquartile range) before and after; confirm dispersion drops on RAM and motherboard models.

### 2.3 Multimodal vision and text sanity check (opt-in gate on top candidates)
- **Problem:** Text rules cannot catch a seller who lists `Form Factor: UDIMM` and a UDIMM model number while uploading a photo of a laptop SODIMM, bent CPU socket pins, or missing GPU shroud fans.
- **Changes:**
  - Add an optional second-stage verifier (`verifier.py`) triggered only on listings that pass price, spec, and text gates (typically 5 to 20 listings per day).
  - Inspect the primary listing photo + title + description with a fast vision-capable model to flag photo-vs-text mismatches, physical damage, or hidden `*READ*` caveats.
  - Cache verdicts by `item_id` so each candidate is verified at most once. Fail open or mark "unverified" if no API key is configured.
- **Verification:** Test fixture set including real mislisted SODIMM photos, bent-pin board photos, and clean desktop parts.

---

## Week 3 (Days 15 to 21): Multi-marketplace expansion

Stop relying on eBay alone. Introduce a clean adapter layer so all marketplaces share one scoring, decision, build-planning, and alert pipeline.

### 3.1 Normalized marketplace adapter layer (`adapters/`)
- Define a shared `MarketplaceListing` contract (`source`, `listing_id`, `url`, `title`, `price`, `shipping`, `tax_rate`, `condition`, `seller_rep`, `buying_options`, `posted_at`, `image_url`, `details`).
- Refactor `ebay_api.py` behind `adapters/ebay.py` without changing existing eBay behavior.
- Teach `deal_decision.py` to apply marketplace-specific tax rules (for example, 0% sales tax on peer-to-peer PayPal G&S trades vs 7.5% on eBay).

### 3.2 `/r/hardwareswap` adapter (`adapters/hardwareswap.py`)
- **Why first:** Enthusiast-grade gaming PC parts, zero eBay seller fees, zero sales tax (immediate 7.5% to 15% landed cost advantage), shipped PayPal Goods & Services protection, and public confirmed-trade flair.
- **Changes:**
  - Poll `/r/hardwareswap/new.json` (polite User-Agent and rate limit) every 2 to 3 minutes for `[USA-*] [H] ... [W] PayPal` posts.
  - Parse post tables and bullet lists into individual part listings with shipped prices, seller trade count, and timestamp links.
  - Route parsed parts into the unified feed, Assembly recommendations, and Discord alerts with a one-click "PM Seller" template.
- **Verification:** Fixture suite of 30+ real post formats (Markdown tables, bullet lists, bundle pricing, local-only vs shipped) with strict unit tests.

### 3.3 eBay ending-soon auctions in the main workflow (`adapters/ebay_auctions.py`, `shopping_plan.py`)
- Integrate `FLIP_AUCTION_WATCHLIST` into the main Assembly and Scanner views instead of keeping auctions isolated in `alerts.py`.
- Show exact **Max Bid** (working backward from target build profit, shipping, and tax) and fire T-15 minute Discord reminders only when current bid + headroom clears your threshold.

### 3.4 Secondary marketplaces and local intake (`adapters/jawa.py`, Deal Desk intake)
- Evaluate Jawa.gg public listing access for PC-specific gaming hardware (no server/laptop noise).
- Add a fast **Quick Intake** flow (URL or pasted text from Facebook Marketplace, OfferUp, or Micro Center open-box) that scores landed cost against your live market DB and active build slots in one step, without scraping or bypassing anti-bot protections.

---

## Week 4 (Days 22 to 30): Zero-friction buying, delivery, and build ops

Close the loop from clicking a deal to selling the finished PC.

### 4.1 One-click "Offer sent" and "Bought" pipeline (`inventory.py`, `static/assembly.js`, `app.py`)
- **Offer tracking:** Clicking the Best Offer helper lets you log "Offer sent ($X)" with a 24-hour soft hold on that build slot, preventing accidental double-buys while waiting on a seller response.
- **One-click purchase logging:** Clicking "Mark bought" creates an `ordered` inventory row pre-filled with exact delivered cost, marketplace link, item ID, purchase date, and auto-calculated return deadline (30 days for eBay MBG, 180 days PayPal G&S).
- **Dismiss / hide memory:** Persisted per `listing_id` so rejected deals never clutter the feed again.

### 4.2 Always-on background worker and actionable alerts (`deal_worker.py`, `alerts.py`)
- Package a simple Windows startup/background runner for `deal_worker.py` with live health status in the UI header (last scan age, API budget remaining, active adapters).
- Upgrade Discord/email alerts to be **build-aware**: tag alerts with which active build slot they complete (for example, "Completes your LGA1700 build, est. +$185 profit") and include direct action links (`View`, `Offer $X`, `Evaluate`).

### 4.3 Delivery, bench-test, and profit calibration loop (`inventory.py`, `local_flip.py`)
- Add an **Incoming & Testing** queue sorted by return deadline urgency (highlighting any untested part within 5 days of its return cutoff).
- Add a fast per-part bench-test checklist (GPU stress/temps, CPU/board POST + all RAM slots, RAM MemTest/XMP) stored on the inventory item.
- Automatically feed completed local PC sale prices from `data/builds.json` back into `local_flip.py` baselines so target buy prices stay calibrated to your real local market (Gainesville/Florida) and show net profit per build and turnaround days.

---

## Execution cadence

- Work one numbered milestone at a time on `engineering-pass` (or short feature sub-branches merged into `engineering-pass`).
- Every milestone ships with unit tests, live-data verification where applicable, and updated benchmarks before moving to the next milestone.
- Merge `engineering-pass` back to `main` at each weekly checkpoint once the full Python + JS + Playwright test suite is green.
