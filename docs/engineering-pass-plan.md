# Engineering pass plan

Branch: `engineering-pass`

## Objective

Turn this repo from a regex-driven eBay scanner into an automated PC-part procurement engine. Optimize for four hard metrics:

1. **Profit per hour:** Maximize `(local build sale - landed parts cost - DOA/return loss)` divided by your active sourcing, buying, and testing time.
2. **Signal-to-noise:** Zero mislisted form factors, zero hidden defects, zero stale comps.
3. **Deal throughput and latency:** Catch underpriced parts and price drops across multiple marketplaces in under 60 seconds.
4. **Zero operational drag:** One click from alert to offer or purchase, automatic inventory intake, return-window protection, and closed-loop local pricing calibration.

---

## Architecture overview

Break the current monoliths ([scanner.py](file:///C:/Users/Quinlan/eBayArbitrage/scanner.py), [inventory.py](file:///C:/Users/Quinlan/eBayArbitrage/inventory.py), [app.py](file:///C:/Users/Quinlan/eBayArbitrage/app.py), flat `scan_cache.json`) into five decoupled layers backed by a single WAL-mode SQLite operational database (`data/engine.db`):

```
[Marketplace Adapters] -> [Hybrid Parser + Vision Gate] -> [Pricing & EV Engine] -> [Build Optimizer] -> [Execution & Ops]
 eBay BIN / Offers         Deterministic SKU catalog        Rolling sold comps       Capital velocity     Offer & buy state machine
 eBay Auctions             Structured LLM fallback          Active BIN floor index   Slot marginal value  Return-window guardian
 /r/hardwareswap           Multimodal photo verification    Seller & fault risk EV   Combo seed scoring   3-min bench-test flow
 Jawa.gg / Local intake                                     Local sale calibration   Consumable stock     Auto-generated flip copy
```

---

## Phase 1: Core storage, ingestion speed, and eBay yield

Eliminate the bottlenecks that currently waste quota, throttle refreshes, and reject good deals.

### 1.1 Unified SQLite store (`storage/db.py`, `data/engine.db`)
- Replace `data/scan_cache.json` (19 MB flat file rewritten every scan), `data/details_cache.json`, `data/bin_cache.db`, `data/alerts_sent.json`, `data/triage.json`, and `data/sold_comps.csv` with normalized SQLite tables in WAL mode:
  - `listings`, `listing_events` (first seen, price changes, relists, ended/sold), `market_observations`, `market_valuations`, `seller_profiles`, `offers`, `inventory`, `builds`, `vision_verdicts`, `scan_cursors`.
- Keep JSON/CSV export hooks for backups and debugging.

### 1.2 Delta ingestion and price-drop sniping (`engine/ingestor.py`)
- Store high-water `creationDate` and seen `item_id` cursors per search so incremental polls fetch only new listings (< 2 seconds, ~5 to 8 API calls per cycle).
- Decouple the slow 30-day `Combo` sweep (`details=True`, up to 50 pages) from the fast 60-second component loop.
- Emit `price_drop` events when a tracked listing cuts its price, and track `days_listed`. Stale listings (> 7 days) and recent price cuts signal motivated sellers with much higher Best Offer acceptance rates.
- Prioritize detail fetches by highest projected build impact and discount instead of arbitrary list order.

### 1.3 Calibrated condition, fault, and seller-trust gate (`engine/risk.py`, `deal_decision.py`)
- Extract seller feedback count, feedback percentage, account history, and return policy from Browse API payloads and cache seller reputation in `seller_profiles`.
- Expand hard fault detection (`*read*`, `absent`, `as pictured`, `dead slot`, `missing pin`, `coil whine`, `artifact`, `repasted`, `repaired`, `for parts`).
- Replace the binary `working_evidence_missing` cliff with calibrated condition tiers:
  - `verified_working`: explicit affirmative working claim, zero faults.
  - `protected_used`: eBay Used (`3000`), zero faults, strong seller reputation (>= 98.5% positive, >= 50 feedback) and buyer protection / returns accepted.
  - `rejected`: any confirmed fault, untested/as-is, wrong form factor, or low-trust unverified seller.
- Compute a risk-adjusted expected value (EV) incorporating estimated DOA/return probability so high-margin protected listings are not discarded blindly.

### 1.4 Dedicated Best Offer and auction sourcing lanes (`engine/bidding.py`)
- **Best Offer lane:** Surface clean, working `best_offer=True` listings priced up to +15% over market, ranked by listing age, prior price cuts, and gap to your `80% of listed price` offer target.
- **Ending-soon auction lane:** Fold `FLIP_AUCTION_WATCHLIST` into the main Assembly and Scanner feed with an exact **Max Snipe Bid** (`max_delivered - shipping - tax`) and T-15 minute push alerts when headroom clears your target margin.

---

## Phase 2: Hybrid SKU extraction, multimodal vision gate, and pricing truth

Close the accuracy gaps that regex and static CSVs cannot solve.

### 2.1 Canonical SKU catalog + hybrid parser (`engine/parser.py`, `data/sku_catalog.json`)
- Maintain a structured SKU/MPN lookup table mapping real part numbers (GPU board partners, motherboard models, RAM MPNs, JEDEC codes) to exact canonical variants, form factors, VRAM, DDR gen, Wi-Fi, socket, and tier.
- Stage 1 (deterministic, 0 ms): SKU catalog + regex fast path handles ~90% of listings at zero cost.
- Stage 2 (structured LLM extraction, opt-in): Triggered only on complex combos, multi-part desktops, or ambiguous high-discount candidates to extract full part lists and subtle defect statements (`*READ*`, "two absent SATA connectors", "B1/B2 slots dead") into strict JSON.

### 2.2 Multimodal vision verification gate (`engine/vision_gate.py`)
- Runs strictly on the small set of listings that already clear price, spec, and text gates (typically 5 to 25 listings per day), permanently cached by `(item_id, image_hash)`.
- Sends the primary listing photo(s), title, specifics, and description to a fast vision model with a fixed inspection schema:
  - Physical form factor verification (288-pin desktop DIMM vs 260/262-pin laptop SODIMM, ATX vs mATX/ITX, retail cooler vs OEM blower).
  - Visible hardware damage (bent CPU/socket pins, missing GPU fans or shroud, bare green OEM RAM PCB with no heatspreader, missing I/O shield or PCIe latch, burn marks).
  - Photo-vs-text contradiction check (catches mislabeled liquidator listings like `307332082590` where text says UDIMM and the photo shows SODIMM).
- Returns `pass`, `warn`, or `reject` with a one-line physical finding before any alert fires.

### 2.3 Continuous market valuation engine (`engine/pricing.py`)
- Retire `ALLOW_PRICES_CSV_FALLBACK` in favor of a live composite valuation table in `engine.db`:
  - **Sold comp layer:** Rolling 30-day dated sold comps with recency decay, `<15` median / `15 to 24` middle-3 / `25+` middle-5 estimator, and IQR dispersion bounds.
  - **Active BIN floor layer:** Scheduled daily floor refresh for your top ~150 tracked gaming parts (within daily Browse quota) to detect market drops immediately instead of waiting for sold comps to lag.
  - **Tiered sub-buckets:** Separate gaming heatspreader RAM from bare OEM RAM, Wi-Fi ATX boards from budget mATX boards, and retail AIB GPUs from OEM Dell/HP/Acer pulls.
  - **Liquidity score:** Track sales velocity and comp density per SKU so high-liquidity parts rank above slow movers.
- **Self-calibrating local flip model (`local_flip.py`):** Regress actual sold build outcomes in `builds` against GPU tier, CPU platform, and days-to-sell so target buy limits automatically track real local clearing prices instead of static estimates.

---

## Phase 3: Multi-marketplace expansion

Stop depending on a single marketplace. Route every source through one `MarketplaceAdapter` contract (`adapters/base.py`) with marketplace-specific tax, fee, and buyer-protection rules.

### 3.1 `/r/hardwareswap` real-time adapter (`adapters/hardwareswap.py`)
- Poll `/r/hardwareswap/new.json` on a polite cadence for `[USA-*] [H] ... [W] PayPal` threads.
- Parse Markdown tables and bullet lists into normalized per-part listings with shipped PayPal G&S prices, confirmed-trade flair counts, and timestamp image URLs.
- Apply **0% sales tax** in landed-cost math (immediate 7.5% structural edge over eBay) and provide a one-click pre-filled PM template (`"PM sent for [Part] at $X shipped"`).

### 3.2 Jawa.gg adapter (`adapters/jawa.py`)
- Ingest PC-gaming-only listings via documented public endpoints or feeds (high gaming-part signal, near-zero server/laptop noise, built-in buyer protection).

### 3.3 Retail open-box and local deal intake (`adapters/intake.py`)
- Support official/public open-box and clearance feeds (for example, Micro Center local store open-box stock or manufacturer refurb drops when enabled).
- Add a one-paste **Deal Desk Intake** for Facebook Marketplace, OfferUp, or local bundle links that parses parts, computes landed cost + drive factor, and scores them directly against your active build slots (without scraping or bypassing anti-bot gates).

---

## Phase 4: Build-centric procurement optimizer

Optimize for completed builds and cash velocity instead of isolated part discounts.

### 4.1 Marginal build-completion ranking (`engine/optimizer.py`)
- Rank every live listing across all marketplaces by **Capital Velocity** (`expected_build_profit / expected_days_to_cash`) and **Slot Completion Impact**.
- Example: if a build already holds 3 owned parts ($220 sunk) and needs only a GPU to list tomorrow, an 8% below-market RTX 3060 Ti that unlocks +$160 profit immediately outranks a 20% discount on a stray motherboard for a platform you have no parts for.
- Support multi-build planning across active shelves with automatic part reservation.

### 4.2 Whole-system and combo seed scoring
- Value CPU+Mobo+RAM combos and used full gaming PCs as **build accelerators** (calculating exact cost to swap/add the 1 to 2 missing pieces) rather than assuming full part-out resale.

### 4.3 Consumables floor and reorder tracking
- Maintain live cost baselines for repeatable build kits (mATX glass case, 600W to 650W bronze/gold PSU, 1TB NVMe, tower cooler) and alert when stock drops below your target buffer (for example, < 2 builds on hand).

---

## Phase 5: Zero-friction buying, delivery, and workbench ops

Compress everything outside building the PC into single-click actions.

### 5.1 Offer and purchase state machine (`engine/orders.py`, `static/assembly.js`)
- **Offer Sent:** Logs `(listing_id, marketplace, offer_amount, sent_at, expires_at)` and places a 24-hour soft hold on that build slot to prevent accidental double-buys while waiting on sellers. Tracks acceptance rates by discount percentage and seller age to tune future offer strategy.
- **Mark Bought:** One click inserts an `ordered` row in `inventory` with exact delivered cost, marketplace URL, item ID, purchase date, and auto-computed return cutoff (30-day eBay MBG / 180-day PayPal G&S).
- **Persistent Dismiss:** Hides rejected listings across refreshes and suppresses relists via `(seller, normalized_title)` fingerprints.

### 5.2 Always-on background daemon and build-aware alerts (`deal_worker.py`, `alerts.py`)
- Run `deal_worker.py` as a clean Windows background service / tray task with a compact `/ops` health view (adapter status, scan latency, daily API quota, funnel drop-off by reason, vision gate verdicts).
- Push **only** high-signal Discord/mobile notifications: build-completing parts, verified high-EV snipes, price drops on watched items, and T-15 minute auction reminders with deep links (`View`, `Offer $X`, `Mark Bought`, `Dismiss`).

### 5.3 Delivery, return-window guardian, and bench-test flow
- **Incoming & Testing queue:** Sorted by return-window urgency, surfacing any delivered-but-untested part within 5 days of its return cutoff.
- **3-minute bench-test checklist:** Per-part pass/fail flow (GPU stress/temps/VRAM, board POST + all DIMM slots + PCIe/audio/LAN, CPU thermals/pins, RAM XMP + MemTest). A failed test immediately surfaces the direct return link and deadline.
- **Flip Listing Generator:** When a build hits `built`, auto-generate a ready-to-paste Facebook Marketplace / Jawa listing (clean spec sheet, expected 1080p/1440p FPS ranges for the CPU+GPU pairing, target ask price, and walk-away floor) and record the final sale price to close the pricing calibration loop.

---

## Codebase hygiene and quality gates

- Decompose monolithic modules (`scanner.py`, `inventory.py`, `app.py`) into focused packages (`storage/`, `adapters/`, `engine/`, `web/`) as each phase lands.
- Remove duplicate decision fields (`spread_is_deal` vs `is_deal`) and dead flat-file caches once migrated to SQLite.
- Ship every milestone with automated Python + JS + Playwright verification plus live-data audit scripts before moving to the next milestone.
