<div align="center">

# eBay Arbitrage

**Python and Flask deal scanner that queries eBay's Browse API for US PC hardware listings, extracts part models, and ranks profit against local median sold prices.**

![Python](https://img.shields.io/badge/Python-3-3776AB?style=flat-square&logo=python&logoColor=white)
![Flask 3.1](https://img.shields.io/badge/Flask-3.1-000000?style=flat-square&logo=flask&logoColor=white)
![eBay Browse API](https://img.shields.io/badge/eBay-Browse_API-E53238?style=flat-square&logo=ebay&logoColor=white)

[What it does](#what-it-does) · [Architecture](#architecture) · [Local setup](#local-setup) · [Usage](#usage) · [Configuration](#configuration) · [Testing](#testing)

</div>

---

eBay Arbitrage scans newly listed US eBay CPUs, GPUs, motherboard and CPU combos, and desktop PCs. It parses hardware models from titles, item specifics, and descriptions, compares total listing cost (price, shipping, and sales tax) against local median sold prices in `data/prices.csv`, and ranks listings by estimated profit.

## What it does

- **Automated deal scanner.** `/` and `GET /api/deals` query eBay's Browse API across four hardware categories, filter out empty boxes, accessories, lots, and laptops, and cache scan results in memory for 90 seconds. Pass `?refresh=1` to bypass the cache.
- **Single-listing evaluator.** `/evaluate` and `POST /api/evaluate` accept an eBay listing URL, an item ID, or manual part details. You can edit extracted components in the browser and recalculate profit margins live.
- **Fallback part pricing.** `prices.py` and `POST /api/price` look up exact matches in `data/prices.csv`. When no exact match exists, the lookup falls back to motherboard chipset, RAM DDR generation and capacity, or the lowest VRAM variant for ambiguous GPUs.
- **Sold-price dataset builder.** `collect_sold.py` and `data/sold_parser.py` parse copied eBay sold-search pages under `data/raw/<part>/`, deduplicate sales, and rebuild `data/prices.csv` with dated backups.
- **API retries and caching.** `ebay_api.py` caches OAuth2 client-credentials tokens, retries `429` and `5xx` responses with backoff, and caches item details for 12 hours in `data/details_cache.json`.

## Architecture

```mermaid
flowchart LR
  EBay["eBay Browse API (OAuth2)"] --> API["ebay_api.py (retries + 12h details cache)"]
  API --> Scanner["scanner.py (filtering + regex extraction)"]
  CSV["data/prices.csv"] --> Prices["prices.py (exact + fallback lookup)"]
  Prices --> Scanner
  Scanner --> Flask["app.py (Flask, 90s scan cache)"]
  Flask --> UI["Scanner UI (/) and Evaluator (/evaluate)"]
  Sold["collect_sold.py + data/sold_parser.py"] --> CSV
```

## Local setup

### Prerequisites

- Python 3
- An eBay Developer Production keyset (`EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`)

### Install and configure

1. Clone the repository and install dependencies.

```bash
git clone https://github.com/QuinOG/eBayArbitrage.git
cd eBayArbitrage
pip install -r requirements.txt
```

2. Copy `.env.example` to `.env` and add your eBay credentials.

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

Open `http://127.0.0.1:5000` for the deal scanner or `http://127.0.0.1:5000/evaluate` to score an individual listing.

### CLI utilities

| Command | Action |
| --- | --- |
| `python scanner.py` | Runs a scan and prints matching deals to the terminal. |
| `python check_categories.py` | Validates the eBay category IDs in `config.py` against eBay's Taxonomy API. |
| `python collect_sold.py` | Refreshes sold-price data on Windows (supports part names, `--days`, `--start-page`, and `--build-only`). |

See [data/README.md](data/README.md) for sold-price collection workflow details.

## Configuration

Tune scan thresholds and buyer location settings in `config.py`:

| Setting | Default | Purpose |
| --- | --- | --- |
| `SALES_TAX_RATE` | `0.075` | Sales tax rate added to listing cost. |
| `TAX_ON_SHIPPING` | `True` | Applies sales tax to shipping cost when `True`. |
| `MIN_PROFIT` | `20.00` | Minimum dollar profit required to include a deal. |
| `SEARCHES` | CPU `164`, Combo `131511`, Desktop `179`, GPU `27386` | eBay category IDs queried during each scan. |
| `LISTINGS_PER_SEARCH` | `50` | Maximum listings fetched per category. |
| `MAX_LISTING_AGE_HOURS` | `4` | Filters listings older than this threshold. |
| `ITEM_LOCATION_COUNTRY` | `US` | Country filter for eBay Browse API queries. |
| `BUYER_ZIP` | `32607` | Buyer ZIP code used for shipping estimates. |
| `SCAN_CACHE_SECONDS` | `90` | In-memory cache duration for `GET /api/deals`. |

## Testing

Run the Python `unittest` suite and the JavaScript part-parsing tests:

```bash
python -B -m unittest discover -s tests -t . -v
node tests/test_parts.js
```

<details>
<summary>Project structure</summary>

```text
eBayArbitrage/
├── app.py                  Flask server (/, /evaluate, /api/deals, /api/evaluate, /api/price)
├── scanner.py              Listing filtering, part extraction, and profit scoring
├── ebay_api.py             OAuth2 client, Browse API queries, retries, and 12h cache
├── prices.py               CSV price loader with exact and fallback matching
├── config.py               Tax, profit threshold, category IDs, and cache settings
├── collect_sold.py         Windows clipboard helper for collecting eBay sold listings
├── check_categories.py     eBay Taxonomy API category validator
├── data/                   prices.csv, sold_parser.py, and data/README.md
├── templates/              Jinja2 templates (index.html, evaluate.html)
├── static/                 Vanilla JS (main.js, evaluate.js, parts.js, theme.js) and CSS
├── tests/                  6 Python unittest files and test_parts.js
└── plans/                  Implementation notes (001 through 011)
```

</details>
