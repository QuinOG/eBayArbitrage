# PC deal desk test plan and execution record

Date: December 6, 2026. Scope: the current working tree, including the deal desk and month-long combo scan. This replaces the testing policy in plan 002. Historical plans remain as implementation history; their directions to assert current faulty behavior must not guide new tests.

## Acceptance rules

A buyer must not receive a profitable valuation for hardware that is not included. Exact models need supporting listing evidence. History, compatibility, recommendations, photographs and the seller's replacement PC do not establish inclusion. Explicit exclusions override a title mention. Conflicting models remain unresolved. An absent price is unknown, not a free item.

Acquisition costs include purchase, shipping, tax, repairs and pickup. Resale projections deduct the selected exit's fees and shipping. The offer ceiling respects both budget and target profit. Blank resale estimates remain unknown. Seller drafts never label or reveal the private ceiling, never exceed it, and never send a message or commit to buying. Actual recovered cash stays separate from projected resale proceeds.

Saved deals, comps, pickup checks and private costs must survive reload. Changed evidence cannot silently reuse old conclusions. Seller claims cannot tick the buyer's verification checklist. Failure to save, parse, fetch or refresh must be visible and must not destroy previously valid data. Untrusted listing text must render as text. Tests must not use live API credentials, overwrite production data, send messages, or use the desktop clipboard.

## Test strategy

Start from buyer expectations and worked calculations, not implementation output. Keep existing regression tests that check distinct behavior. Use units for parsers, money and decision boundaries; HTTP and file integration tests for wiring, persistence and failures; real Chromium journeys for the UI. E2E tests use the real Flask app and business logic with only eBay replaced at its external boundary. Every browser test gets a new context. Test files and caches use temporary directories. External browser traffic is blocked. Live platform behavior is a separate opt-in contract check, never the default suite.

The screenshot listing is retained in `tests/fixtures/history_combo.json` with its original item ID and source URL. Prices in its assertions are synthetic: CPU $300, board $200, RAM $100, GPU $1,500. At $1,000 plus $7.04 shipping and 7.5% tax, the included $600 parts produce a **-$482.57** spread. This expectation does not depend on today's price CSV.

## Traceability and risk selection

| Rule | Priority | Case and smallest convincing level | Expected outcome | Execution evidence |
| --- | --- | --- | --- | --- |
| EVID-01 | High | Exact screenshot, scanner and both intake APIs; `test_listing_evidence` | GPU absent from inventory and reference totals; no false bent-pin warning | Reproduced red, regression passes |
| EVID-02 | High | History, test setup, upgrade, photo, recommendation, bare optional GPU versus explicit inclusion; units | Only affirmative GPU inclusion adds a combo GPU | Parameterized negative and positive cases pass |
| EVID-03 | High | Exclusions in description after a title model; scanner and desk integration | Removed component is never valued | Reproduced red, regression passes |
| EVID-04 | High | CPU suffixes, multiple GPU models, capacity ambiguity, MPN conflict; units and desk API | Material differences remain unresolved | Existing and new evidence tests |
| EVID-05 | High | Real-listing RAM text: exclusion lists, capability and bandwidth statements, Optane, soldered memory, GPU memory, other listings pasted into a description; units plus desk API | No RAM value without an included module; legitimate RAM controls still count | `test_listing_evidence`, reproduced red, passes |
| EVID-06 | High | "Not working", "for parts" in title or eBay condition; unit with a working control | Models stay visible, value is $0, never a deal | `test_listing_evidence`, reproduced red, passes |
| MONEY-01 | High | Whole/parts worked example, shipping-tax toggle, fee and tax boundaries; JS units | Literal expected totals; 48 cost combinations respect ceiling and expense invariants | `test_desk_model.js`, `test_money_contracts.js` |
| MONEY-02 | High | At, one cent below, one cent above ceiling; missing estimates; zero versus blank; decision table | Correct ask, counter, pass or arrange-test action; no private ceiling label in draft | 11 decision table cases plus existing JS cases |
| MONEY-03 | High | Projected versus recovered cash; browser | Entering recovered cash does not change projected profit | Browser journey |
| PRICE-01 | High | Withheld exact, board fallback, unknown VRAM variant; unit/integration | No disputed price leaks through lookup fallbacks | Backend and scan coverage regressions |
| PRICE-02 | High | Missing/invalid API price, negative/nonfinite shipping; API boundary | Unknown is not silently converted into $0; invalid rows do not discard later pages | `test_ingestion_contracts`, Pass |
| DATA-01 | High | Sold-page condition, formats, shipping, date, duplicates, median, thin samples; file integration | Provenance rules reflected in exported data; best-offer asks not treated as confirmed proceeds | `test_backend_contracts`, existing parser tests |
| DATA-02 | High | Truncated input, invalid price table, failed CSV/cache write, restart; temp files | Prior valid files survive; bad records do not prevent startup | Backend/parser contract tests |
| SCAN-01 | High | Zero/one/many pages, duplicate page, missing next, 10,000 cap, later-page failure | No silent first-page limit; partial coverage disclosed; retained results survive failures | `test_ebay_api`, `test_scan_coverage` |
| SCAN-02 | High | DDR3 in title/specifics/platform; DDR4/5/unknown/GDDR3/compatibility controls | Exclude supported DDR3 combos; retain unknowns for review | `test_scan_coverage` |
| SCAN-03 | Medium | Two concurrent clients, fresh/expired/exact-boundary cache, force refresh, partial failure | One shared successful scan; failures retry and coverage stays attached | `test_http_contracts`, `test_api` |
| HTTP-01 | High | Wrong body types, booleans as money, NaN/Infinity/negative, text limits, hostile URLs | 400 responses; no unintended network fetch or arbitrary exception text | Intake and HTTP contract suites |
| AUTH-01 | High | Correct/wrong/malformed/Unicode Basic auth, every route, cross/same-site API access | Protected content only with valid credentials; no public cache | Remote preview and backend contract suites |
| UI-01 | High | Screenshot scanner card to desk import | Same listing and supported parts; no phantom GPU | Browser journey |
| UI-02 | High | Vague PC, costs, whole/parts exit, first message, actual cash, pickup checks | Honest unknowns, explainable ceiling, useful draft, seller evidence separate | Browser journey |
| UI-03 | High | Exact GPU, over-budget counter, firm and negotiable replies | Model checklist; bounded counter or pass; no sending | Browser journey |
| SAVE-01 | High | Save, reload, restore, remove, blocked/corrupt storage | Durable browser state or visible failure, no silent overwrite | Browser journeys |
| STATE-01 | High | Evidence edits, reanalysis, changed models, delayed response and new deal | Stale drafts disabled; old responses and valuations cannot replace new state | Browser journeys |
| UI-04 | Medium | Evaluator link/manual input, edits, failed submission, invalid money | Updated calculations or visible validation; no stale actionable result | Browser journeys |
| XSS-01 | High | Hostile title/model text and URLs, real rendered DOM | Text stays inert, unsafe URLs not actionable | Parts helper tests and browser journey |
| ACCESS-01 | Medium | Keyboard tabs, light/dark theme, narrow viewport | Reachable panels, persisted theme, no horizontal overflow | Browser checks; see final limitations |
| TOOL-01 | Medium | Taxonomy diagnostic and collector loop with fake desktop adapters | Correct category path, median-date/short-page/page-limit stops; never close a non-eBay window | Ingestion and collection workflow tests, Pass |

## Baseline and confirmed failures

The existing 111 Python tests and two JS scripts were useful parser/scoring/API regressions. They did not establish browser persistence, async state, end-to-end extraction, or ordinary narrative inclusion. They were kept, not deleted to inflate the new suite. No old assertions have been weakened to accept a regression.

The first evidence run executed eight test methods and produced 11 failing assertions/subcases. It reproduced the phantom GPU, history contamination, false damage, ignored description exclusions, and first-GPU-wins behavior. One expectation needed correction: the real screenshot's MPN explicitly lists both 5800X and 5800X3D. A separate history-only test now isolates the history behavior, while another test requires the original MPN conflict to remain visible. This correction preserves an actual uncertainty instead of declaring a preferred CPU exact.

The initial HTTP contract run produced 10 failing assertions/subcases: booleans became $1, evaluator text limits differed from the desk, and a dependency exception was returned to the browser. The initial JS money contract failed because `true` became $1. The backend delegate recorded 4 failures and 10 errors before fixing truncated parsing, wrong-shaped cache entries, unsafe cache replacement, withheld-price fallbacks, and the remote preview's same-site API gate.

## Quality and independence

The backend audit and browser suite were delegated to Opus 5.5 at medium effort at the user's request. The parent reviewed expectations separately, but already knew much of the implementation; this is not a blind independent audit. Test counts are descriptive, not acceptance targets. Branch coverage identifies gaps and does not certify correct hardware interpretation.

`python tests/mutation_check.py` creates disposable copies and reintroduces three plausible defects: unrestricted description inclusion, ignored exclusions, and rounding a ceiling up. The intended business assertions must fail. Compilation errors do not count as detecting a mutation. The checkout remains unchanged.

## Execution and exit decision

Final local execution: Windows, Python 3.14, Node 24.14.0, Playwright 1.65.2, Chromium. `npm test` passed after the fixes. It runs these commands in sequence and stops on failure:

| Check | Result | Status |
| --- | --- | --- |
| Python unittest discovery with branch measurement | 172 test methods, no skips or failures | Pass |
| JS helper, desk model, money contracts | Three scripts; includes 48 cost combinations and 11 decision cases | Pass |
| Chromium journeys | 32 tests with four workers and zero retries | Pass |
| Disposable-copy mutation checks | Three deliberate defects detected by business assertions | Pass |
| `git diff --check` | No whitespace errors | Pass |
| Hosted Windows/Ubuntu CI workflow | Configured in `.github/workflows/tests.yml`; not pushed or run remotely | Unrun |

Measured Python coverage is 1,474 of 1,659 statements, with 754 branches measured. Coverage.py's combined report rounds to 87%. This excludes browser execution and is not a percentage of hardware descriptions understood. Individual modules: app 95%, deal desk 95%, eBay 91%, prices 96%, scanner 88%, sold parser 81%, collector 77%, taxonomy diagnostic 88%, remote entry point 77%.

The first 28 browser cases exposed two remaining damage-negation failures in the screenshot case. Extending the assertion to all damage flags caught the phrase "no broken or damaged ports" after "no bent pins" was fixed. Both browser cases now pass. Browser tests also reproduced and verified fixes for evaluator invalid money, network error recovery, the label after removing the open saved deal, corrupt storage overwritten on Save, unknown shipping normalized to zero during scanner import, and old saved analysis remaining actionable after extraction rules changed.

Corrupt browser data is preserved in a recovery key before any replacement save. Older analyses have no current `evidence_version`; their costs and notes restore, but their offer and drafts require evidence review. The DDR3 filter now also ignores a seller's old-PC history. No existing regression test was deleted. The old test-baseline policy is marked historical and superseded.

The audit corrected an earlier explanation of the RTX 4090 estimate. The historical export contains 54 records, but the $3,062.19 median used the 33 not marked best offer. Best-offer asks were excluded. The value remains withheld because it is not verified as a current resale price, not because best-offer asks contaminated that median.

After restarting the ordinary local app, a browser smoke check of the screenshot's inclusion and history text showed only CPU, board and RAM, no false damage flag, and a -$244.02 reference spread using the unchanged legacy CSV. This is separate from the deterministic fixture's -$482.57 spread and does not verify market prices. The first smoke-check submission targeted a non-submit button; the actual Evaluate button then completed successfully. The temporary incognito tab was closed.

## Live scan audit, December 7, 2026

The synthetic cases passed while real listings were still mispriced. A read-only eBay scan through the local app (1,345 listings, 1,195 of them combos) was saved, and every deal and GPU valuation was compared with its listing text. A sample of 60 of the 90 RAM values read from item specifics or descriptions was also reviewed.

The new tests first produced 14 failing assertions. A first version of the fix then removed a motherboard because "Motherboard box" appeared in a not-included list, and could have dropped RAM from "XMP supported". Five failing controls were added before those rules were narrowed.

Rescoring the saved scan changed 22 listings and reduced flagged deals from 37 to 29. A fresh scan through the restarted app also reported 29 deals and no search errors.

Repeat this audit after parser changes. Compare old and new parts for the same saved listings and read each difference.

Open findings, not changed because they are pricing policy:

- Two title-only desktops (Ryzen 9 9950X3D with RTX 5090 near $2,300 to $2,500) rank first. Their details could not be loaded, so inclusion and seller legitimacy are unverified.
- A Supermicro combo is valued from one $3,999.99 sale of a single 128GB DDR5 server module, applied to a 4x32GB kit.
- An Alienware OEM motherboard is priced as an average retail Z270 board.

## Remaining gaps and limits

- Unrun: live eBay schema/rate-limit contract checks, approved sold comps and real resale-price accuracy. The automated tests use offline fixtures and block unmocked HTTP. No live sold pages were collected and no seller messages were sent.
- Unrun: Firefox, WebKit, real mobile devices and assistive-technology review. Chromium covers 375px layouts and keyboard tab behavior; this is not a full accessibility audit.
- Unrun: actual Tk clipboard, real Win32 key injection, Cloudflare tunnel and Waitress process startup. Collector control flow uses fake adapters; the remote middleware is exercised directly through WSGI.
- Unrun: full 1,579-listing browser performance benchmark, chart hover/focus/jump details, every filter combination, the browser's native unload prompt, disk power-loss recovery and multi-process cache writers. No performance threshold has been invented.
- Some uncommon CPU/GPU families, older board variants and parser/CLI failure branches remain uncovered. Coverage output lists exact lines. Conservative evidence handling can leave a legitimate optional part unknown; the seller must confirm inclusion.
- Conflicting or misleading seller claims still need human verification. Tests verify interpretation rules, not the physical contents of a seller's box. Legacy price data remains an undated reference without individual source URLs.

Exit decision: the planned high-risk regression and browser cases pass locally. The remaining items above are explicit gaps, not claimed passes. Hosted CI and additional browser/platform validation are the next verification steps.

Natural-language interpretation has an open-ended input space. This suite can cover supported cases and regressions, not prove that every future eBay description is understood. New misclassified listings should be minimized into fixtures and added with their expected included parts before changing the parser.
