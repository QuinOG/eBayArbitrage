# Scanner coverage

The scanner now searches GPUs, CPUs, motherboards and RAM by brand family instead of fixed model lists. It pages through each search window within a page budget and keeps every listing it finds. Each scan report says whether coverage was complete or partial and why. Gaming minimums live in `config.GAMING_MIN_SPEC`, so you can change them without editing code.

## How a component search works

| Search | Query | Window | Paging |
| --- | --- | --- | --- |
| GPU | `(rtx,gtx,rx,radeon,arc,vega)` | 4 hours | up to `SCAN_MAX_PAGES_PER_QUERY` (10) pages of 200 |
| CPU | `(ryzen,i3,i5,i7,i9,core ultra)` | 4 hours | same |
| Motherboard | no keywords, whole category 1244 | 4 hours | same |
| RAM | `(ddr4,ddr5)` | 4 hours | same |
| Combo | hardcoded model list (unchanged) | unchanged | up to 50 pages, eBay's 10,000 result cap |
| Desktop | hardcoded model list (unchanged) | unchanged | unchanged |

- `config.SEARCHES` lists brand `families`. `scanner.query_groups` packs them into `(a,b,c)` OR queries of at most `SEARCH_QUERY_MAX_CHARS` (100) characters. Today every search fits in one group. A longer family list splits into several groups, and the scanner runs every group.
- `scanner.run_search` runs each group, merges the results and drops duplicates by item id only. There is no limit of one listing per category or per model. Ten RTX 3060 listings stay ten rows.
- Component searches have no `max_price`. Price, condition and minimum spec are judged locally after the search, so a cheap modern part is never cut by a query price cap.
- Motherboards sweep the whole category. A word list missed 133 chipset spellings found in local sales data, such as B650E, X870E, B550I, A520I, AX370, AB350N, H370M and Q370. The local minimum spec check removes old platforms afterwards.
- Every model in `prices.PRICES` that meets the minimums is matched by a family word. `tests/test_scanner_coverage.py` checks this, so a new family in the price data that the search would miss fails the test.

### Budgets

| Setting | Default | Meaning |
| --- | --- | --- |
| `SCAN_MAX_PAGES_PER_QUERY` | 10 | Pages per query group, unless the search sets `max_pages` |
| `SCAN_PAGE_BUDGET` | 150 | Pages for one full `scan_all` across all searches |
| `SCAN_BUDGET_RESERVE` | 200 | Calls kept back from `EBAY_DAILY_CALL_BUDGET` (4500); paging stops when only the reserve is left |

At 10 pages of 200, one query covers 2,000 listings in its 4 hour window. The fast lane runs 1 page per search.

### Coverage report

Each search report from `scan_all` carries:

- `coverage`: `complete`, `partial` or `failed`.
- `complete`: false when anything was left unread. `app.feed_status` turns this into `scan_incomplete`, and the scan page shows "partial coverage".
- `stop_reason`: the first reason paging stopped.
- `coverage_notes`: plain sentences explaining any gap.
- `queries`: one entry per query group with its own pages, fetched count, total and stop reason.
- `models_identified`, `listings_by_model` (top 50) and `below_min_spec`.

| `stop_reason` | Cause | Listed in `errors` |
| --- | --- | --- |
| `page_limit` | Hit the page cap for the query | No |
| `scan_page_budget` | The scan's page budget ran out, so later groups were skipped | No |
| `result_cap` | Reached eBay's 10,000 result offset | No |
| `daily_budget` | Only the daily call reserve is left | Yes, as a warning |
| `pagination_error` | eBay ended or repeated pages early | Yes, as a warning |
| `api_error` | A request failed after some listings arrived | Yes |

Page caps are kept out of `errors` on purpose. `deal_worker` treats any error as a failed scan and starts full reconciliation scans, which would spend the budget every cycle.

## Gaming minimums

Edit `config.GAMING_MIN_SPEC`. The checks in `scanner.py` read it on every call.

| Part | Default rule | Passes | Fails |
| --- | --- | --- | --- |
| Intel CPU | 8th to 9th gen i7-8700 or better, 10th to 11th gen i5-10400 or better, 12th gen and newer i3-12100 or better. Older generations fail. `intel_cpu_allow` adds exceptions (i7-8086K). | i3-12100F, i5-10400F, i5-14600KF | i3-3220, i5-3470, i7-4790K, i3-10100 |
| Core Ultra | tier 5 or higher | Core Ultra 5 245K, Core Ultra 7 265K | Core Ultra 3 |
| Ryzen | Ryzen 5 or higher and model 2600 or higher | Ryzen 5 5500, Ryzen 7 9800X3D | Ryzen 3 3200G, FX-8350 |
| NVIDIA GPU | per series floor: GTX 1070, GTX 1660, RTX 2060, RTX 3050, RTX 4060, RTX 5050. A newer series passes at the newest floor's tier. | RTX 3050, GTX 1660 SUPER, RTX 5070 Ti, RTX 6070 | GTX 960, GT 1030, RTX 6030 |
| AMD GPU | RX 5600 XT, RX 6600, RX 7600, RX 9060. Vega 56 or better and Radeon VII pass. 3 digit RX, R series and HD fail. | RX 6600, RX 7900 GRE, RX 9070 XT | RX 580, RX 6500 XT |
| Intel Arc | A580 or better, B570 or better. Newer letters pass. | Arc B570, Arc B580 | Arc A380 |
| Motherboard | DDR3 boards and the `obsolete_board_chipsets` list fail: H110, B150, H170, Z170, Q150, Q170, B250, H270, Z270, Q250, Q270, A320, X79, X99, X299, X399, TRX40 | A520M, H610M, B450M, B850, X870E | A320M, H110M, Z97, X99 |
| RAM | DDR4 or newer, desktop, at least 8 GB in total | DDR4 1x8GB, DDR5 2x32GB | DDR3, DDR4 4GB, laptop SODIMM, server RDIMM |

Workstation GPUs and GT cards also fail. Budget parts that are still worth building with (i3-12100, Ryzen 5 5500, RX 6600, RTX 3050, Arc B570, A520 and H610 boards, 8 GB DDR4) pass on purpose.

### Unsupported variants

`scanner.unsupported_variant` rejects these even when the model would pass:

- Engineering and qualification samples (`ES`, `QS`, "engineering sample").
- Mining cards: CMP cards, "mining edition", "no video outputs", "headless".
- Laptop or MXM graphics in GPU listings.
- Mac edition cards.
- Registered or RDIMM server memory in RAM listings.

`deal_decision` reports these as `unsupported_variant` and other failures as `below_min_spec`. Both block a deal. The existing gates are unchanged: used condition, working evidence, exact variant match, delivered cost in cents and a credible dated comps snapshot.

## Sales data and comps

I inspected the local `data/*sales_clean.csv` files and ran a trial import into a scratch file. Live files were not changed, and `data/sold_comps.csv` was not created.

| File | Rows | Status ok | Sale dates |
| --- | --- | --- | --- |
| gpu | 5,616 | 4,040 | 2025-12-08 to 2026-11-27 |
| cpu | 2,207 | 1,744 | 2022-08-08 to 2026-11-27 |
| mobo | 2,115 | 1,289 | 2022-05-15 to 2026-11-27 |
| ram | 2,309 | 1,984 | 2021-02-14 to 2026-11-27 |

Trial import results (`--today 2026-12-12`): GPU 1,763 rows, CPU 955, motherboard 657, RAM 430, 3,805 rows in total. Sale dates in the result run from 2026-08-29 to 2026-11-27. Accepted offer rows are the largest rejected group (GPU 2,136, CPU 784, motherboard 623, RAM 966) because the real sale price is unknown.

Today, 2026-12-12, 0 of 1,141 variants have a credible snapshot. The newest sale is 15 days old, which fails the 7 day recency rule. If the data ended today, 22 CPU, 58 GPU, 1 motherboard and 9 RAM variants would be credible. So no deal can pass until fresh dated sales are imported. The scanner does not fake current comps.

To repeat the trial without touching live data:

```
python market_comps.py --comps-file <scratch>/trial_comps.csv --today 2026-12-12 import-sales-clean gpu --src data/gpu_sales_clean.csv
python market_comps.py --comps-file <scratch>/trial_comps.csv --today 2026-12-12 coverage
```

## Gaps

- The 100 character query limit and how eBay splits words like "core ultra" are assumptions. I made no real API calls to confirm them.
- Combo and Desktop searches still use hardcoded model lists. They belong to the specialist tools and were left alone.
- The fast lane reads 1 page per search, so in a busy window it reports partial coverage.
- `deal_worker` only reacts to `errors`. It does not see page limit partials, so it does not schedule a deeper scan for them.
- `static/main.js` labels non-Combo scopes "Newest page". The web UI belongs to another agent and was not edited.
- Q series and small form factor chipset spellings depend on the whole-category motherboard sweep. A busy 4 hour window can exceed 2,000 board listings.
- DDR6 is not in the RAM families yet. Add `ddr6` to the RAM search and keep `ram_min_ddr` when it ships.
- Motherboard comps are thin. Only 1 board variant was credible even on 2026-11-27, because sales spread across many exact models.
- `FLIP_AUCTION_WATCHLIST` is unchanged.
