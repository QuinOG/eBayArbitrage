<div align="center">

# PC Deal Desk

**Make a better call on your next used PC deal.**

Review listing evidence, set an offer ceiling, scan eBay, and plan builds around parts you own.

[![Tests](https://github.com/QuinOG/eBayArbitrage/actions/workflows/tests.yml/badge.svg)](https://github.com/QuinOG/eBayArbitrage/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1-000000?logo=flask&logoColor=white)
![eBay Browse API](https://img.shields.io/badge/eBay-Browse_API-E53238?logo=ebay&logoColor=white)

[Features](#features) | [Screenshots](#screenshots) | [Local setup](#local-setup) | [Configuration](#configuration) | [Testing](#testing)

</div>

![PC Deal Desk showing GPU listing evidence and a private offer ceiling](docs/screenshots/deal-desk.png)

PC Deal Desk is a local Python and Flask workbench for buying used PC hardware. Paste a marketplace listing or load an eBay item, separate stated parts from missing details, and work out what you can pay before contacting the seller.

## Features

| Workspace | What you can do |
| --- | --- |
| **Deal desk** | Review seller claims, flag unknown hardware, save deals in your browser, draft seller messages, and track pickup checks. |
| **Costs & offer** | Set a private ceiling, account for purchase costs, and compare whole-PC resale with part-out estimates. |
| **eBay scanner** | Filter CPU, combo, desktop, and GPU listings, inspect costs and estimated profit, then send a listing to the desk. Cached results load before background refresh. |
| **Listing evaluator** | Score one eBay URL, item ID, or pasted listing. Edit part values and recalculate profit and your maximum price. |
| **Inventory** | Track owned parts and acquisition costs, move purchased deals onto your shelf, and record completed builds. |
| **Build planner** | Find suggested local PC builds around your inventory and match scanner listings to missing parts. |

### How pricing works

Part references come from `data/prices.csv`, with conservative caps from active used Buy-It-Now listings through the eBay Browse API. Active BIN pricing requires at least three clean comps, removes the lowest outlier when five or more exist, and applies a 15% discount below the floor. Results are cached in SQLite for seven days.

Estimates depend on the listing evidence and values you enter. Missing models stay unknown. Active asking prices are not completed sales, and local flip estimates use static baselines.

## Screenshots

These captures show the current app in dark mode with synthetic listings, fictional prices, and demo inventory. They are examples of the workflow, not live deals or verified market values. Click an image to inspect it at full size.

### Plan the offer

Keep your budget and price ceiling private while accounting for pickup, repairs, and resale costs.

![Costs and offer workspace with budget inputs and the maximum listing offer](docs/screenshots/costs-and-offer.png)

### Scan eBay listings

Compare listing costs and estimated parts value. The scanner also shows near misses when nothing clears your profit target.

![eBay scanner showing category filters, scan metrics, and near-miss listings](docs/screenshots/scanner.png)

### Evaluate one listing

Inspect the extracted parts, adjust their values, and see the effect on profit and your price ceiling.

![Listing evaluator showing a CPU, motherboard, and RAM bundle with editable values](docs/screenshots/evaluator.png)

### Manage your shelf

Track quantities, cost basis, and the parts available for your next build.

![Inventory workspace showing demo parts and capital invested](docs/screenshots/inventory.png)

### Find the next build

Review suggested builds, missing components, and projected economics before buying more parts.

![Build planner showing suggested PCs built around demo inventory](docs/screenshots/build-planner.png)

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

## Project notes

- [Deal desk design](plans/012-pc-deal-desk.md)
- [Test coverage and strategy](plans/013-test-plan.md)
- [Sold-price data workflow](data/README.md)
- [Known gaps and planned work](TO-DO)
