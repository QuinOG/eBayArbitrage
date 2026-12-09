# PC deal desk: research, implementation and validation

Research performed December 5, 2026, America/New_York. Browser timestamps after 00:00 UTC fall on December 6. All competitor inspection used public pages in an incognito browser. No accounts were created, no subscriptions purchased, and no seller was contacted. The interface, code and wording in this repo are original. No competitor code or assets were imported.

## Existing app

| Flow | Existing implementation | Decision |
| --- | --- | --- |
| Ingestion | `ebay_api.py`: official Browse API, application OAuth token, category searches, item details, retry handling, shipping and a details cache | Reused. One live item load was verified with the configured credentials. |
| Search and ranking | `config.py` categories; `scanner.py` extraction and reference-price spread; `/api/deals`; `static/main.js` category/confidence/minimum/sort controls and scatterplot | Kept at `/scanner`, including refresh and scan caching. Added transfer into the desk. |
| Pricing | `prices.py` exact/fallback lookup over `data/prices.csv`; `/api/price` | Kept. The new desk labels this as legacy reference data with unknown sale dates. It does not fill resale estimates automatically. |
| Manual listing evaluation | `/evaluate`, `/api/evaluate`, editable part values, shared `static/parts.js` escape/money helpers | Kept. The desk reuses its listing shape and the same scanner/parser vocabulary. |
| Saved listings | No listing persistence was found. Theme preference was the only browser storage | Added browser-local saved deals, costs, evidence snapshots, manual comp records, replies and personal checks. |
| UI | Flask/Jinja, plain JavaScript, IBM Plex fonts, graphite/paper themes | Extended in the same stack, using the existing colors, fonts and helpers. No new dependency. |

The original scanner's `profit` field remains a simple reference-price spread before selling fees, repair and travel costs. Its aggregate headline and footer now explain this limit. The desk's separate projected profit uses entered selling costs. Nothing in the desk treats the scanner's spread as actual cash recovered.

## Evidence log

Observation means the public UI performed the described action. It does not independently verify the marketplace data, a valuation, API rights or an advertising claim. Advertised means wording or controls were visible but the claimed operation was not verified. Unverified means a gate, failure or unavailable public flow prevented verification.

### UsedGamer

| Scenario / finding | Source URL | User action | Product response | Evidence status |
| --- | --- | --- | --- | --- |
| Specific GPU | https://www.usedgamer.com/search?q=RTX+3060+12GB | Search for a used RTX 3060 12GB | Results loaded with model/VRAM, condition, source marketplace, price, shipping on some rows, and listing freshness. eBay results appeared separately from other sources. The unfiltered query also returned laptops and whole PCs containing the GPU. | Observed search and results. Listing accuracy and availability were not independently verified. |
| Search controls | Same search URL | Inspect category/source selectors and sort controls | Category and marketplace choices, chronological/price ordering, and result-count choices were visible. | Controls observed; every filter combination was not exercised. |
| Vague gaming PC | https://www.usedgamer.com/search?q=i7+RTX+gaming+PC | Search the vague specification | Results loaded with build summaries, GPU, system RAM and storage where parsed. Some titles still contained an unspecified CPU or multiple GPU options. No public paste-and-appraise workflow was found in this search. | Observed search. It did not resolve the exact parts of our hypothetical vague PC. |
| Deal ranking | https://www.usedgamer.com/ | Inspect ranked offers | Cards displayed price differences against a typical price, normalized hardware attributes, marketplace and age. Other-source comparison cards were separated from current eBay cards. | Display observed; ranking methodology and valuations not independently validated. |
| Alerts | https://www.usedgamer.com/pricing | Inspect alert availability | A paid plan described model price ceilings, keyword/brand/category criteria, and push/email/SMS delivery. | Advertised and subscription-gated, unverified delivery. No alert was created. |

Useful ideas: distinguish source and freshness; normalize exact variant details; keep a direct original-marketplace link; make filters reduce component-versus-complete-build noise. A cross-market asking-price comparison cannot establish realized resale profit.

### RigFlip

| Scenario / finding | Source URL | User action | Product response | Evidence status |
| --- | --- | --- | --- | --- |
| Vague gaming PC appraisal | https://rigflip.net/?listing=1773803713761798 | Open the public PC example and its parts detail | An August 2026 snapshot displayed a $600 ask and $845 parts total. The CPU retained a suffix ambiguity, i7-11700/F; the board was identified at chipset/socket level. The app listed individual value sources for each part. | Public appraisal observed. This was a historical example, not an appraisal of our input or proof of a profitable sale. |
| GPU inside a PC | Same example URL | Inspect the graphics-card row | An RTX 3060 12GB valuation was supported by a list of current asking offers, with new and used conditions mixed. Values ranged widely. | Source rows and conditions observed. No standalone GPU search/intake was available in the inspected public flow. |
| Whole versus parts | https://rigflip.net/ and public example above | Inspect the proposed flip workflow | The site describes buying locally and reselling the PC or its parts. The public appraisal compares the ask to a parts sum. It did not expose a separate whole-PC exit calculation after fees and shipping. | Parts comparison observed; realized whole-versus-parts outcomes unverified. |
| Local alerts | https://rigflip.net/ | Read process and FAQ | City subscriptions and periodic local scans with email notifications were described. The FAQ says subscribers in a city receive the same finds and directs the buyer to contact the seller. | Advertised, paid workflow unverified. No conclusion about approved data access follows from these claims. |
| Feed access | https://rigflip.net/deal-feed/ | Open the linked feed | Only a skip link was rendered in this session. The landing page offered sign-in and subscription entry points. | Unverified feed. We could not determine whether the empty view was an access gate or rendering problem. |

Useful ideas: show the component value breakdown and its source evidence, preserve ambiguities, and keep physical testing with the buyer. Improve on the example by keeping new/used and asking/sold evidence distinct and by subtracting exit costs.

### BuildNFlip

| Scenario / finding | Source URL | User action | Product response | Evidence status |
| --- | --- | --- | --- | --- |
| GPU comp lookup | https://buildnflip.app/app/ | Open Price Check, enter RTX 3060 12GB and run the search | Category, condition, country, exact-match, exclusion and sort controls were visible. The submitted search ended in a connection-error message. Browser diagnostics showed a cross-origin request failure. | Search attempt observed; sold comp data unverified. |
| Vague PC comp lookup | Same app URL | Search gaming pc i7 RTX | The same search UI accepted the text, then reported the same connection failure. | Search attempt observed; no successful appraisal or model extraction verified. |
| GPU inventory / forecasts | Same app URL | Add an in-hand GPU at $180 buy, $240 sell estimate, $15 shipping, with fee toggle off | The row showed $45 projected gain. Dashboard profit remained $0 while $180 appeared as cash tied up. | Local public app behavior observed. Account-backed persistence was gated behind signup. No real sale was made. |
| Whole PC inventory | Same app URL | Add a full-build row at $400 buy and $600 sell estimate with default fees | A second inventory row and combined $580 acquisition balance appeared. The row displayed a fee-adjusted gain while dashboard profit remained $0. | Local behavior observed. Exact production fee rules and realized accounting were not independently audited. |
| Comps and planning promises | https://buildnflip.app/ | Read feature descriptions | The site advertises sold-price summaries, outlier flags, custom buying thresholds, part cost planning and inventory age warnings. | Advertised. Search backend unavailable during inspection; advanced reports and account features unverified. |

Useful ideas: separate in-hand capital from completed-sale profit; enter exit fees and shipping explicitly; preserve a parts cost breakdown. Inventory aging is a sensible next feature, but this release focuses on buying decisions and cash recovery.

### Aggario

| Scenario / finding | Source URL | User action | Product response | Evidence status |
| --- | --- | --- | --- | --- |
| Specific GPU / ceiling | https://aggario.com/try | Enter RTX 3060 12GB, $220 ask and $180 hard maximum; build the brief | The public brief used the entered ceiling for its opening draft. It explained that its value range came from the asking price and condition because no comps were supplied. | Observed deterministic public demo. Its estimate was not independent market evidence. |
| Vague gaming PC | Same demo URL | Replace the input with Gaming PC i7 + RTX, $400 ask and pasted vague text; retain the $180 ceiling | The brief generated generic risks, questions and a copyable message. It retained the ceiling, but did not identify exact parts or ask CPU/GPU-model-specific questions. | Observed. Hardware-specific evidence handling is an opportunity for this repo. |
| Counteroffers / takeover | https://aggario.com/ and https://aggario.com/try | Inspect draft and account entry points | Sending remains with the buyer. The public demo described negotiation replies, saved deals and persistent watches as account features. No public seller-reply box was available in the inspected demo. | Manual review/send behavior observed; authenticated counteroffer and takeover workflow unverified. No account was authorized. |
| Access boundaries | https://aggario.com/ | Inspect marketplace capability notices | The site distinguishes credential-dependent official API connections from manual listing imports and explicitly limits automated seller contact. | Capability notices observed; the underlying integrations and approvals were not verified. |

Useful ideas: a hard price ceiling enforced in code, copyable drafts, clear transfer to the original marketplace, and source-specific access boundaries. This desk additionally avoids deriving a market value from the asking price.

## Feature matrix and priority

| Priority / feature | Before | Shipped | Next step / dependency |
| --- | --- | --- | --- |
| P0. Bring a listing into one decision | Manual evaluator and eBay details | Paste Facebook/eBay text and retain the link, or load eBay through existing Browse access; scanner transfers its listing snapshot | A Facebook link is never fetched. No Facebook live feed is implemented. |
| P0. Exact parts with honest unknowns | Existing extractors and missing-part warnings | Reuse extractors; retain source text; flag incomplete VRAM, conflicting models and excluded parts. i7 + RTX stays unknown. | Broader hardware catalog coverage requires a maintained catalog and its license terms. |
| P0. Questions that affect purchase | Generic scanner flags | CPU/GPU identity, board/RAM information, PSU/storage and test evidence; GPU-only intake does not ask for a CPU | More rule coverage can use documented manufacturer specs. No inferred compatibility guarantee. |
| P0. Personal upgrade | Editable cost in evaluator | All-in acquisition cost, private budget ceiling, buyer PC notes and compatibility items still to verify | Exact automatic compatibility needs board partner dimensions, PSU connectors, BIOS support and a licensed/maintained specification source. |
| P0. Whole versus part out | Sum of CSV part prices | User-entered estimates for two strategies, separate selling fees/shipping, acquisition costs and target profit; transparent ceiling equation | Add labor, return allowance or holding costs in estimates/target today. Separate fields only if needed. |
| P0. Seller conversation | None | First draft, pasted reply, explicit counter-price confirmation, firm-price handling, bounded next draft and copy/open actions | No sending or binding offer endpoint exists. Any future implementation needs supported integration, required user authorization and explicit per-action approval. |
| P0. Pickup evidence | None | GPU/PC-specific tests; RTX 3060 variant check; personal checkboxes and observations saved independently of seller text | Wider model-specific test rules need verified manufacturer documentation. No model temperatures are invented. |
| P0. Persistence | None | Browser-local saved deal records and a saved-deal search/purpose filter | Cross-device sync needs authenticated storage and an explicit privacy design. Browser storage can be cleared or unavailable. |
| P1. Comp provenance | Aggregate CSV, with missing dates/URLs | Manual model, source URL, observation/sale date, condition, price including shipping, asking versus user-reported sold classification; capture date also retained | Fresh sold data requires documented sold-data capability and approved/licensed access. Existing Browse access is not treated as sold-history entitlement. |
| P1. Forecast versus cash | No realized-cash ledger | Separate actual acquisition spend, cash recovered, actual selling costs, remaining inventory notes and completed-sales flag | Item-level realized inventory accounting is next. Do not sum forecasts into recovered cash. |
| P1. Source-aware feed | eBay categories and filters | Existing eBay feed preserved with desk handoff | Additional marketplaces require each platform's documented capability and approved access or licensed supply. No scraping or undocumented endpoints. |
| P1. Budget/model alerts | None | Not shipped | Existing eBay search can support an approved-access scheduled worker, deduplication and opt-in delivery. Other feeds require their own approvals. Email/SMS needs a delivery service and user notification preferences. |
| P2. Inventory aging | None | Notes and cash recovery only | Date-based aging can be built over saved acquisitions; no platform dependency, but durable authenticated storage would improve reliability. |
| P2. Outlier/variant comp filtering | CSV aggregation | Manual condition and variant fields | Meaningful statistics need sufficiently recent, comparable licensed sold data with source and condition. |

Overlooked ideas supported by observation: prevent component searches from being polluted by full PCs/laptops; distinguish shipping from sticker price; preserve suffix ambiguity; expose comp condition mixing; show money tied up before a sale; clear resale estimates when identified hardware changes; prevent old analysis from silently covering edited listing text.

## Implementation boundaries

- `/` is the desk. `/scanner` and `/evaluate` remain available. `/api/deals`, `/api/evaluate` and `/api/price` keep their existing contracts.
- `/api/desk/analyze` accepts a pasted listing or an eBay identifier. Manual inputs do not cause any external request. It validates URL schemes/hosts, text sizes, kind, specifics and finite nonnegative acquisition amounts.
- `deal_desk.py` adds evidence and test rules around the existing scanner. A kit specification can be useful even when its RAM SKU is unverified; the UI says so. Extraction is rule-based and does not read images.
- `static/desk-model.js` holds pure money and drafting rules. Max offers round down to cents. A negative computed ceiling is shown as no viable offer. Unknown resale estimates remain blank, not zero-valued evidence.
- Fixed acquisition costs = shipping + repairs/upgrades + pickup + tax on shipping when selected. The target-profit ceiling is `(net resale - target profit - fixed acquisition costs) / (1 + purchase tax rate)`. The upgrade ceiling replaces net resale minus target with the user's all-in budget. When both flip and budget limits exist, use the lower.
- Fees are editable assumptions, not claims about a marketplace's current fee schedule. Gross resale should include any buyer-paid shipping included in that fee base. Additional taxes on repairs/pickup belong in those entered costs.
- No copied draft mentions a private budget or ceiling. A proposed counteroffer may contain a price at or below the ceiling. A firm price above the ceiling produces a pass message without a number. A vague PC asks for specs before pricing.
- The seller's price is an explicit input. The app does not guess a counter price from arbitrary numbers in the reply. A firm-price phrase can be detected; the buyer can also mark it explicitly. Drafts remain reviewable. No messages are sent.
- Changed listing evidence disables copying until reanalysis. Reanalysis clears personal checks. Changed part identities clear resale estimates. Costs and seller claims do not automatically become physical verification.
- Existing legacy sold-page collection scripts were neither run nor extended. Their existence is not evidence of an approved live sold-data integration.
- Official eBay Browse documentation inspected: https://developer.ebay.com/develop/api/buy/browse_api . It documents application-token listing search and item detail methods. Its automotive compatibility examples are not a PC compatibility catalog.

## End-to-end demos

The two Load buttons create explicitly labeled fictional inputs. They do not create a marketplace listing or imply a completed sale.

### Vague PC

Inputs: Gaming PC, i7 + RTX; $400 ask; $30 repair allowance; $20 pickup; 0% purchase tax; $450 budget; $100 target. Whole gross estimate $650, 10% fee plus $5 fixed, $40 outbound shipping. Part estimates total $500, 10% fee plus $6 fixed, $50 outbound shipping.

Expected and browser-observed:

- CPU, GPU, motherboard and RAM remain unknown. The seller gets questions for exact CPU and GPU/VRAM, board/RAM, PSU/storage and a demonstrated boot/load test. The private ceiling does not appear in that first message.
- All-in at asking = $450. Whole net resale = $650 - $65 - $5 - $40 = $540. Whole forecast profit = $90. A $100 target permits a conditional listing offer of $390. The separate budget permits $400, so $390 governs.
- Part-out net resale = $500 - $50 - $6 - $50 = $394. Forecast profit at asking = -$56. The part-out target ceiling is $244. These are assumptions awaiting part identification and sale evidence.
- Pasting the seller's request for more detail retains the ask-for-specs decision and a useful next message.
- Pickup checklist includes identity, GPU and CPU tests, memory, storage SMART, PSU, ports/network and final price/serial record. Seller text checks no boxes.
- Saved and reopened after a browser reload. A manually checked identity item remained 1/11 personally checked.
- Entering $450 actual spend, $300 actual recovered and $25 selling cost produced a -$175 cash position while leaving projected whole profit at $90. It did not claim a $90 realized gain.

### Used RTX 3060 12GB

Inputs: MSI RTX 3060 12GB, $200 ask, $10 pickup, 0% tax, $200 all-in upgrade budget. Seller counters at $230.

Expected and browser-observed:

- GPU identified as RTX 3060 12GB from the listing text, still seller-stated. No missing CPU question.
- All-in at asking = $210. Max listing price = $190. A negotiable $230 counter produces a $190 conditional counter draft that does not disclose the budget or ceiling.
- Replacing the seller reply with a firm $230 price changes the decision to pass. The pass draft contains no ceiling number.
- GPU-Z/physical label checks, 8GB-versus-12GB variant verification against the exact board maker's specs, stock load/VRAM tests, temperatures/artifacts, connectors, fans and display outputs are included.
- Personal pickup checks begin unchecked. A seller's claim that the card works does not verify it.

### Verification record

- Baseline: 83 Python tests and the existing `tests/test_parts.js` passed before changes.
- 96 Python tests passed, along with both `node tests/test_parts.js` and `node tests/test_desk_model.js`. `git diff --check` passed. Added API tests cover vague/exact/conflicting/excluded parts, kit specifications, system RAM mistaken for VRAM, boundary validation and the existing eBay adapter.
- Added money tests cover fees, shipping, tax, target profit, rounding down, blank versus zero estimates, negative ceilings, privacy, counteroffers and firm prices.
- Live eBay request through `/api/desk/analyze` succeeded with the existing configured credentials for item `168908195444`, returning the Lenovo RTX 3060 12GB listing. This verifies item access, not sale history or another marketplace's rights.
- Manual comp capture in the browser retained a source URL, date, condition, price type and captured date. It did not alter resale estimates.
- Clipboard copy succeeded in the browser. If clipboard permission fails, the app selects the draft for manual copying. A reply that contains a price but lacks a confirmed counter-price input asks the buyer to enter it before a price-based response.
- All three workflow tabs were checked at 1440, 1024, 768, 390 and 320 CSS pixels. No horizontal overflow, clipped form controls or missing visible field labels were found. The light-theme toggle was also exercised. The desktop and phone layouts were visually inspected.
- Editing listing evidence disabled both copy actions and hid the usable offer limit. Reanalysis restored drafts and reset personal verification checks.
- The pre-existing test suite still emits a `ResourceWarning` for an unclosed temporary input file in `data/sold_parser.py`. Tests pass; that parser cleanup is outside this change.
- No purchases, binding offers, real seller communications, paid features or authenticated competitor flows were tested.

## Interface validation

The desk uses the existing graphite/paper palette and IBM Plex family. Green marks the private offer limit and save action. The primary action is saving the reviewed decision. The voice uses hardware names, prices, missing evidence and explicit actions.

The frontend skill's landing-page gate is run and its result is recorded separately. It expects a full-screen marketing hero, equal page-wide margins, imagery, a scroll moment and a marketing footer. Those rules conflict with preserving a working application that has a saved-deal rail, compact intake and functional forms. The desk retains the application layout. These gate results are not reported as a pass. Browser checks of the actual workflow and responsive layout are separate from that gate.

Latest result: `GATE: FAIL 20 (round 2 of 3)`, with no waivers. The prior contrast finding was fixed. Remaining findings:

| Check | Count | Why retained |
| --- | --- | --- |
| hero-fill, hero-screen, section-height, one-section | 5 | A working desk uses compact controls and variable-length evidence rather than viewport-sized marketing sections. |
| text-only, no-visual | 2 | The intake is a real form. Decorative images would displace the buying workflow. |
| cta, copy-fact | 2 | The initial state offers two functional demo buttons and a listing form. It makes no invented price or number claim. |
| moment-none | 1 | No scroll scene is needed to evaluate hardware. |
| off-grid, container-edges, container | 8 | The header spans the app, while the main area sits beside the saved-deal rail. The skip link remains keyboard-accessible. The title and price intentionally share an input row. |
| section-air | 1 | A rule separates official eBay loading from manual intake. |
| menu-toggle | 1 | The checker mistakes the theme toggle for a mobile menu. Navigation stays visible; the control changes the color theme. |

The checker also retained warnings about marketing button vocabulary, action count, navigation family, share metadata and small application labels. No stock assets, invented business facts, example contact forms or new brand name were introduced.
