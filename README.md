<div align="center">

# PC Deal Desk (eBay Arbitrage)

**Python and Flask workbench for evaluating used PC hardware listings, scanning eBay Browse API deals with strict active Buy-It-Now pricing, managing personal part inventory, and planning local PC flips.**

![Python](https://img.shields.io/badge/Python-3-3776AB?style=flat-square&logo=python&logoColor=white)
![Flask 3.1](https://img.shields.io/badge/Flask-3.1-000000?style=flat-square&logo=flask&logoColor=white)
![eBay Browse API](https://img.shields.io/badge/eBay-Browse_API-E53238?style=flat-square&logo=ebay&logoColor=white)

[What it does](#what-it-does) · [Architecture](#architecture) · [Local setup](#local-setup) · [Usage](#usage) · [Configuration](#configuration) · [Testing](#testing)

</div>

---

## What it does

- **Deal desk (`/`):** Evaluate a used GPU or gaming PC before you buy. Save listings in browser storage, audit stated parts vs unknowns, set a private price ceiling, draft seller messages, and track personal pickup checks. Delivery notes are in [plans/012-pc-deal-desk.md](plans/012-pc-deal-desk.md).
- **Automated deal scanner (`/scanner` and `GET /api/deals`):** Queries eBay's Browse API across CPU, Combo (30-day full pagination with DDR3 exclusion), Desktop, and GPU categories. Persists scan results to `data/scan_cache.json` so `/scanner` loads cached listings immediately, reuses unchanged active listings on incremental refresh, and drops ended listings.
- **Strict active BIN pricing (`active_bin.py` & `prices.py`):** Combines `data/prices.csv` with a 7-day SQLite cache (`data/bin_cache.db`) of active used Buy-It-Now comps from eBay's Browse API (requiring at least 3 clean comps, trimming the lowest outlier when 5+ exist, and discounting 15% below the floor).
- **Personal inventory & build planner (`/inventory`):** Track parts you own (`data/inventory.json`), generate local-flip PC build plans around your shelf, and cross-reference live eBay scanner listings that fill your missing slots.
- **Single-listing evaluator (`/evaluate` and `POST /api/evaluate`):** Score any eBay listing URL, item ID, or pasted text with live editable part overrides and profit-ceiling calculation.

## Architecture

```mermaid
flowchart LR
  EBay["eBay Browse API (OAuth2)"] --> API["ebay_api.py (retries + 12h details cache)"]
  API --> Scanner["scanner.py (filtering + incremental reuse)"]
  EBay --> BIN["active_bin.py (strict -15% BIN floor + 7d SQLite cache)"]
  CSV["data/prices.csv"] --> Prices["prices.py (exact + fallback + BIN cap)"]
  BIN --> Prices
  Prices --> Scanner
  Scanner --> Flask["app.py (Flask + disk scan cache)"]
  Inv["inventory.py (data/inventory.json)"] --> Flask
  Flask --> UI["Desk (/), Scanner (/scanner), Evaluator (/evaluate), Inventory (/inventory)"]
  Sold["collect_sold.py + data/sold_parser.py"] --> CSV
```

## Local setup

### Prerequisites

- Python 3
- An eBay Developer Production keyset (`EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`)

### Install and configure

1. Clone the repository and install dependencies:

```bash
git clone https://github.com/QuinOG/eBayArbitrage.git
cd eBayArbitrage
pip install -r requirements.txt
```

2. Copy `.env.example` to `.env` and add your eBay credentials:

```bash
cp .env.example .env
```

| Variable | Required | Purpose |
| --- | --- | --- |
| `EBAY_CLIENT_ID` | Yes | eBay Production application client ID. |
| `EBAY_CLIENT_SECRET` | Yes | eBay Production application client secret. |
| `FLASK_DEBUG` | No | Set to `1` to enable Flask debug mode. |

## Usage

### Web application

```bash
python app.py
```

- `http://127.0.0.1:5000/` — **PC Deal Desk** (paste Facebook Marketplace or eBay listings, load demo cases, save deals locally in browser storage).
- `http://127.0.0.1:5000/scanner` — **Deal Scanner** (instant cached load with background incremental refresh, 30-day Combo pagination, and **Review in deal desk** handoff).
- `http://127.0.0.1:5000/evaluate` — **Listing Evaluator** (score one eBay link or pasted listing with editable part values).
- `http://127.0.0.1:5000/inventory` — **Inventory & Build Planner** (manage owned parts, view suggested local-flip builds, and match live eBay listings to your shelf).

The disputed RTX 4090 legacy reference is withheld by `config.PRICE_REVIEWS` and counted as $0 until you enter a verified estimate in the deal desk.

### CLI utilities

| Command | Action |
| --- | --- |
| `python scanner.py` | Runs a scan and prints matching deals to the terminal. |
| `python check_categories.py` | Validates the eBay category IDs in `config.py` against eBay's Taxonomy API. |
| `python collect_sold.py` | Refreshes sold-price data on Windows (supports part names, `--days`, `--start-page`, and `--build-only`). |

See [data/README.md](data/README.md) for sold-price collection workflow details.

### Private remote test

`serve_remote.py` runs the app through Waitress on `127.0.0.1:5001` with HTTP Basic authentication on every route. Keep credentials in the ignored `.remote-test/` directory:

```bash
python serve_remote.py --credentials-file .remote-test/access.json
```

## Configuration

Tune scan thresholds, buyer location, and strict active BIN settings in `config.py`:

| Setting | Default | Purpose |
| --- | --- | --- |
| `SALES_TAX_RATE` | `0.075` | Sales tax rate added to listing cost. |
| `TAX_ON_SHIPPING` | `True` | Applies sales tax to shipping cost when `True`. |
| `MIN_PROFIT` | `20.00` | Minimum dollar profit required to include a deal. |
| `SEARCHES` | CPU `164`, Combo `131511`, Desktop `179`, GPU `27386` | eBay category IDs queried during each scan. |
| `LISTINGS_PER_SEARCH` | `50` | Maximum listings fetched per non-paginated category. |
| `MAX_LISTING_AGE_HOURS` | `4` | Filters listings older than this threshold (Combo uses 30 days). |
| `ITEM_LOCATION_COUNTRY` | `US` | Country filter for eBay Browse API queries. |
| `BUYER_ZIP` | `32607` | Buyer ZIP code used for shipping estimates. |
| `SCAN_CACHE_SECONDS` | `90` | Freshness window before background refresh triggers on `/scanner`. |
| `ACTIVE_BIN_DISCOUNT` | `0.15` | Conservative discount applied below clean active BIN floors. |
| `ACTIVE_BIN_MIN_COMPS` | `3` | Minimum clean active BIN comps required to price a part. |

## Testing

Install test dependencies once:

```bash
python -m pip install -r requirements-dev.txt
npm ci
npx playwright install chromium
npm test
```

`npm test` runs the Python unit/integration suite with branch coverage, JavaScript money and rendering checks, Playwright Chromium E2E journeys on loopback port `5012` (using synthetic fixtures and fake APIs), and targeted mutation checks. For focused runs use `npm run test:python`, `npm run test:unit`, `npm run test:e2e`, or `npm run test:mutations`. See [plans/013-test-plan.md](plans/013-test-plan.md) for test coverage details.

## Limits

Known gaps are listed in [TO-DO](TO-DO).
