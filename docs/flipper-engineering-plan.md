# PC Deal Desk for local builders

The home screen should answer "What can I buy today that helps me sell a finished PC?" A quiet feed is a valid result. The operator should also know if monitoring stopped or the pricing data expired.

This is an engineering proposal. The thresholds below are starting assumptions for validation. The example prices are fictional.

## What the current app gets wrong

| Area | Existing behavior | Consequence |
| --- | --- | --- |
| Feed | [Scanner](../scanner.py#L1022) and [repricing](../scanner.py#L1186) compare a dollar spread to [a $20 floor](../config.py#L11). | A $475 part against $500 passes at 5%. A $36 kit against $40 fails at 10%. |
| Alerts | [Fixed price alerts](../alerts.py#L326) accept a part spread or a local build estimate. [Defaults](../config.py#L113) are $25 and $140. | The alert can disagree with the feed. A promising local resale can hide an overpriced part. |
| Condition | [Search](../ebay_api.py#L29) includes other conditions. [Scanner](../scanner.py#L763) flags some risks without rejecting them. | A warning can coexist with a deal badge. |
| Pricing | [Sold parser](../data/sold_parser.py#L381) can use an unknown accepted offer's asking price. [Lookup](../prices.py#L79) can substitute broader estimates. | A plausible number can conceal missing evidence. |
| Inventory | [Plans](../inventory.py#L339) use selected anchors. [Shelf matching](../inventory.py#L708) and [compatibility](../compat.py#L354) have different coverage. | One recommendation can claim a fit that another path has not checked. |
| Monitoring | [Polling](../alerts.py#L421) runs in a web process. [Delivery](../alerts.py#L381) uses a local sent file. | Closing the process stops monitoring. Multiple workers can repeat a send. |

## One decision for every surface

Keep the existing Flask app, scanner adapters, manual evaluator, inventory ledger and seller workflow. Put a single, versioned decision function after normalization and final repricing. The deals API, inventory suggestions, counts, saved searches and delivery worker consume its result. Recompute when a price, shipping charge, listing revision, market snapshot or inventory reservation changes. The manual evaluator can still inspect rejected listings without admitting them to Deals.

1. Require a live, purchasable fixed price listing for a used desktop gaming component. Start with exact GPU, CPU, motherboard and desktop RAM kit variants. Expand to storage, power supplies, cases and coolers when their condition and fit can be evaluated. Keep whole PCs, auctions and mixed lots in their existing specialist tools. A current bid cannot establish a purchase price.
2. Resolve the actual item, quantity and selected variant. Exclude accessories, empty packaging, laptop parts, misleading title keywords, unknown configurations and prices for the cheapest unrelated variation. Preserve differences such as Ti, Super, VRAM, DDR generation and module count.
3. Fetch detail for promising candidates. Require affirmative seller evidence of working condition and check the condition field, title, description and item specifics for contradictions. Reject faults, untested items, repair stock, intermittent issues, missing essential parts and incomplete evidence. Store the matching excerpt. Handle negation and scope, including "no artifacts" versus "artifacts under load". Do not describe a seller claim as an independent test. Record the actual bench test on receipt.
4. Require a credible sold baseline and known delivered cost. Include price, shipping, estimated destination tax and mandatory charges. Use a conservative upper bound when a cost is estimated. Unknown shipping cannot become free. Show the assumptions. Compare against actual used sold price plus shipping before buyer tax. This intentionally sets a stricter threshold when buyer tax applies.
5. In integer cents, require `100 * delivered_cost <= 90 * market` with a positive market. Do not use rounded display percentages. Make the minimum discount a preference, default 10%. A local profit estimate never overrides the rule. Show eligible parts even if they have no inventory match. Rank matched deals first. Offer a saved filter for only the parts needed now.

Persist listing ID, variant, observed time, condition evidence, cost breakdown, market snapshot ID, decision version, exclusion reasons and expiry. Serve rejected counts in diagnostics only. Expire sold or stale offers and recheck availability before sending. Keep the last valid snapshot for auditing, never as proof that the listing is still live.

## Market data is the dependency to solve first

Use [eBay Browse](https://developer.ebay.com/api-docs/buy/browse/overview.html) for live listings. [eBay restricts Marketplace Insights](https://www.developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html). Do not plan around new access. Start with permitted, dated sold observations entered or imported by the operator from [eBay Product Research](https://www.ebay.com/sellercenter/resources/seller-updates/2024-summer/tools). Verify rights and access before promising an automated provider. Do not treat the existing undated medians as fresh sales.

Keep sale ID, sale date, source, transaction price, shipping, currency, region, condition, model, variant and quantity. Remove duplicates, damaged units, bundles, unknown accepted offers and noncomparable variants. Start with the median of at least eight comparable transactions over 30 days, one within seven days. Suppress alerts if the middle half spans more than 25% of the median or recent prices have dropped enough to erase the discount. Test these thresholds against labeled sales by category. Show sample count, range and age on demand. A cheaper active equivalent can invalidate an inflated estimate. Active asks alone cannot qualify a deal.

Track models missing reliable comps and prioritize refreshing the ones blocking real builds. Distinguish "no qualifying deals" from "no usable price data" and "scan incomplete".

## Recommend the purchase that unlocks a sale

Maintain an inventory unit or lot with remaining quantity, actual cost, purchase date, test result, return deadline, exact model and reservation. Keep unknown cost distinct from confirmed free. Track ordered, received, tested, reserved, installed, sold and returned quantities. Reserve stock transactionally so two builds cannot consume the same unit. Release it on cancellation. Use the same constraint engine everywhere.

| Check | Required evidence |
| --- | --- |
| CPU and board | Socket, board revision, CPU support list, BIOS requirement and update path |
| Memory | Board DDR variant, desktop form factor, module count, slot and capacity limits |
| GPU and power | Card dimensions, slot clearance, PSU capacity and required connectors |
| Enclosure and cooling | Board and PSU form factors, cooler mounting and clearance, radiator conflicts |
| Storage and startup | Compatible interface, usable slots and boot drive, usable display output |

Return fits, conflict or needs verification per constraint, with the exact reason. Missing BIOS or case dimensions cannot count as confirmed. A part may be a valid market deal while its fit remains unknown. Only verified combinations get a "Completes build" claim.

Start from actual tested stock and candidate listings. Enumerate feasible build combinations, prune conflicts early, then select a set of builds subject to quantities, cash budget and sales demand. For a small shelf, bounded search is enough. Compare the best plan with and without each purchase. Prefer additional realizable profit over assigning the full build profit to every possible component. Break ties by days to cash, idle stock released and labor. Penalize repeated purchases that leave the same bottleneck. Show the next missing part, its maximum delivered price and why a cheaper alternative failed.

Use closed local sales of similar complete rigs, with sale date, region, GPU tier and condition, to estimate a conservative sale range. Fall back to an explicit operator estimate labeled as such. Do not infer a reliable local selling price from eBay part totals. Count owned parts at actual cost for accounting. Separately compare selling those parts loose or using them in another build when choosing where to deploy them.

### Example decision

A used RTX 3060 Ti costs $160 delivered against a $200 used median. It qualifies at 20% below market. The $40 savings is distinct from the profit on a complete rig.

A $650 local sale less $320 in tested stock, $160 for the card and $25 for remaining expenses leaves $145. Include labor, travel, consumables, selling fees and an allowance for returns in expenses. With a $125 profit target and no other missing parts, the maximum delivered cost is the lower of $180 from the market rule and $180 from the build budget. If the local sale drops to $620, the build ceiling drops to $150. The $160 part remains a market deal but no longer meets the build target.

An alert should say "RTX 3060 Ti, $160 delivered, 20% below $200. Finishes AM4 build. Estimated profit $145. Limit $180 delivered." Include a link, comp count and age, listing age, condition evidence and fit checks. Never send an offer automatically.

## Monitoring and daily operation

Run one supervised worker independently of the web server. Page through new results with overlapping time windows, deduplicate by listing and variation, reconcile missed windows and recheck active candidates. Budget API calls by category, prioritize bottlenecks, back off on limits and report partial coverage. Persist a heartbeat, last successful scan, oldest unprocessed result and last delivery failure.

Use a small transactional store such as SQLite for a single machine. Write the decision and pending notification together. Claim sends atomically per channel and listing revision. Retry transient failures with backoff, record each channel's outcome, and suppress repeats until a meaningful delivered price drop or a new qualifying event. Revalidate before retries. A provider timeout after acceptance can still duplicate a message. Default to all eligible alerts with optional build-only and digest modes.

After purchase, pause duplicate searches for the reserved slot. Queue incoming parts by return deadline. Carry test results into a build sheet, generate a local listing draft from verified specs and log actual sale price, expenses, hours and days held. Use those results to calibrate future recommendations. Track realized profit per labor hour, days from purchase to sale, idle inventory cost, bad purchases and false alerts.

## Delivery order and acceptance checks

1. Run the new rule in shadow mode on recorded listings. Compare decisions with human labels. Check $180.00 versus $180.01 on $200, $36 on $40, shipping that erases a discount, false model suffixes, broken and untested descriptions, duplicate comps and stale data. Require the feed and alerts to agree before switching defaults.
2. Add the supervised worker and durable delivery. Simulate a restart, simultaneous workers, a sold item, a quota interruption and one failing channel. Verify that partial coverage is visible and successful channels are not resent.
3. Consolidate compatibility and inventory reservations. Test BIOS unknown, DDR mismatch, GPU clearance, missing power connectors, one GPU shared by two proposed builds and a returned part. No uncertain combination may claim completion.
4. Rank by incremental build value. Backtest against completed local sales and include a downside price scenario. Track which recommendations actually become sold PCs before expanding the catalog.
