# PC deal desk

Evaluate a used GPU or gaming PC before you buy. Save a listing, identify parts and unknowns, compare upgrade or flip costs, draft seller messages, and keep your pickup checks separate from seller claims.

The existing eBay scanner and evaluator remain available. Research, the feature matrix, access dependencies, money equations and demo cases are in [the delivery notes](plans/012-pc-deal-desk.md).

It uses only eBay's official Browse API, about 5,000 calls a day.

## Setup

1. Install the dependencies:

   ```
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env`.
3. Fill in your eBay Production keys: `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`.

## Run

Start the web app:

```
python app.py
```

Then open http://127.0.0.1:5000.

The home page is the deal desk. Paste a Facebook Marketplace link and listing text, or load an eBay item using your configured access. Facebook links are stored as references and never fetched. Use **Load vague PC** and **Load used GPU** to try the two labeled demo cases. Click **Save deal** to keep a record in this browser. Saved records include private budgets, notes and checks. Browser storage is not an account or cross-device backup.

Open http://127.0.0.1:5000/scanner for the existing scan. Its **Review in deal desk** action carries a listing snapshot into the desk. The scanner's reference spread excludes selling fees, repairs and pickup costs; enter them in the desk before deciding.

The Combo search loads every available page of active US fixed-price listings in eBay's Motherboard & CPU Combos category (131511), posted in the past 30 days. Other categories keep their newest-page, four-hour search. Confirmed DDR3 combos are excluded using the title, item specifics, description, or identified CPU/board platform. Unknown memory types remain visible for review. Auctions and listings in other countries or categories are outside this search.

The scanner opens with Combo selected and no profit minimum, so every analyzed combo is visible. Use the category checkboxes and Min profit control to narrow the results.

Scan coverage shows analyzed counts, excluded DDR3 listings, unavailable details, unverified dates, and whether pagination completed. eBay limits a search to 10,000 results; reaching that limit or an API failure is reported as incomplete. See the [Browse API specification](https://developer.ebay.com/api-docs/master/buy/browse/openapi/3/buy_browse_v1_oas3.json) and [date filters](https://www.developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html). The first month-long scan may take several minutes because listing details cost one API request each. Details are cached for 12 hours.

The disputed RTX 4090 legacy reference is withheld by `config.PRICE_REVIEWS`. Its $3,062.19 median came from 33 records not marked best offer, out of 54 exported records. Best-offer records were excluded from that median. These records do not establish a current resale price. Historical files remain intact. The app counts its reference contribution as $0, flags it for review, and requires a manual verified estimate.

Scans are cached for 90 seconds. To get fresh results, click **Refresh** on the scanner page.

Command-line scan: `python scanner.py`. Category check: `python check_categories.py`.

Debug mode (auto-reload and the in-browser debugger) is off by default. To turn it on in PowerShell, run `$env:FLASK_DEBUG="1"` before `python app.py`. Keep it off on any shared network.

## Private remote test

`serve_remote.py` runs the app through Waitress on `127.0.0.1:5001`, with HTTP Basic authentication on every page, asset and API route. It requires a JSON credentials file containing `username` and `password` and refuses blank credentials. Keep that file in the ignored `.remote-test/` directory, separate from eBay credentials.

```
python serve_remote.py --credentials-file .remote-test/access.json
```

For remote browser testing, tunnel only this protected port through HTTPS. The temporary Cloudflare test link runs from this machine and stops when its tunnel process exits or the machine sleeps. Saved deals remain local to the browser and URL used for testing. A replacement tunnel URL has separate browser storage.

Local test runtime files are `.remote-test/preview.pid`, `.remote-test/tunnel.pid`, and the corresponding logs. Stop these specific processes to end remote access. The ordinary `python app.py` server remains local and separate.

## The evaluate page

Open http://127.0.0.1:5000/evaluate to score one listing. Enter a listing link, or enter the details by hand. The server finds the parts and their values. You can then edit the values, add or remove parts, and change the price. The page recalculates in your browser as you edit.

## Settings

Settings live in `config.py`.

## Tests

Install test dependencies once:

```
python -m pip install -r requirements-dev.txt
npm ci
npx playwright install chromium
npm test
```

`npm test` runs the Python unit/integration suite with branch coverage, JavaScript money and rendering checks, real Chromium journeys, and three targeted mutation checks. It starts its own loopback fixture server on port 5012 and refuses to reuse a running server there. It uses fake eBay credentials and a fake HTTP API, synthetic prices, temporary cache files, and fresh browser contexts. The real app on port 5000 and your saved deals are separate. No tests collect live sold data or send seller messages.

For focused runs use `npm run test:python`, `npm run test:unit`, `npm run test:e2e`, or `npm run test:mutations`. Browser failures retain traces in the OS temporary directory under `deal-desk-e2e-results`. `E2E_PORT` can select a different unused fixture port. The risk matrix, original failures and verification limits are in [the test plan](plans/013-test-plan.md). GitHub Actions is configured for Windows and Ubuntu; hosted CI needs an actual push to run.

If unreadable saved deals are encountered, the next successful save preserves the original browser data under a `pc-deal-desk-v1-recovery-...` localStorage key before writing the usable records. If the recovery write fails, the original saved data is left intact and the save reports an error. Recovery copies remain in that browser and origin.

## Price data

The price data and how to refresh it are in [data/README.md](data/README.md).

Legacy CSV prices lack individual sale dates and source URLs. The desk labels them as undated references and never auto-fills resale estimates from them. Enter comp sources, dates, conditions and asking versus reported sold prices manually. Live sold history, extra marketplace feeds, alerts and seller messaging require their own verified capabilities and approved access. This release sends no seller messages and makes no binding offers.

## Limits

Known gaps are listed in [TO-DO](TO-DO).
