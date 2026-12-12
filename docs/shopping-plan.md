# Shopping plan (scanner hero build)

`shopping_plan.recommend_build()` combines eligible eBay listings and free owned stock into one coherent build with four slots: GPU, CPU, motherboard and desktop RAM. Each slot holds one item. The function is read-only. It does not write inventory, reserve stock or call eBay.

Example: you own a 32GB DDR4 kit and nothing else. The plan picks the best jointly compatible AM4 CPU, board and GPU listings, and marks the RAM slot as owned.

## Call

```python
import inventory, shopping_plan

plan = shopping_plan.recommend_build(
    listings,                      # scanned listings with deal_decision (deal_decision.apply)
    inventory.load_inventory(),    # inventory rows; not modified
    now=None,                      # datetime or epoch seconds; default: current UTC time
    sold_builds=None,              # inventory.load_builds() rows; None reads builds.json, [] = no local sales
    operator_sale_estimates=None,  # {gpu_model: dollars}
    region="", expenses=None,      # passed to local_flip
    max_options=6,                 # options per slot per platform
    node_limit=5000,               # max combinations evaluated
    alternatives=2,                # extra distinct builds returned
)
```

## Inputs it trusts

| Source | Gate |
|---|---|
| Listings | `inventory.listing_recommendable`: `deal_decision.eligible is True` and `deal_decision.expires_at` is a future ISO UTC time at `now`. Duplicate listing ids count once. Slot from `deal_decision.part` (or a single `parts[].part`), model from `deal_decision.variant`. Cost is `deal_decision.delivered_cents`, else price + shipping + tax. Unknown shipping excludes the listing. |
| Owned stock | `inventory.usable_stock`: status `available`, stage `received` or `tested`, quantity minus active reservations. RAM `quantity` counts sticks and `capacity_gb` is per stick. A 2-stick kit is offered, plus a 4-stick kit when 4 sticks are free. |
| Fit | `compat.check_build` only. Any conflict discards the build. |
| Sale price | `local_flip.estimate_local_sale_range`. |

SO-DIMM, registered memory, unknown DDR, unknown socket and unknown GPU model are excluded before the search.

## Ranking

Best first, compared in this order:

1. Fewest missing core slots.
2. Most owned core slots used.
3. Highest internal margin: conservative sale minus listing cash, owned opportunity cost (`market_value`, else `unit_cost`), build expenses, PSU and case allowances, and budgets for missing slots.
4. Fewest provisional checks, then lowest cash.

Owned parts outrank margin on purpose. A weak owned GPU is therefore used before a better listing.

## Output

```jsonc
{
  "version": "shopping-plan-1",
  "generated_at": "2026-12-12T18:00:00Z",
  "status": "complete" | "partial" | "empty",
  "recommendation": Build | null,
  "alternatives": [Build],                 // distinct listing/owned sets
  "excluded_listings": [{"listing_id", "title", "slot", "reason"}],
  "excluded_stock": [{"item_id", "name", "slot", "reason"}],
  "search": {"platforms", "combinations_evaluated", "pruned_conflicts", "truncated",
             "listing_options", "owned_options", "candidates", "max_options", "node_limit"},
  "notes": [str]
}
```

`Build`:

```jsonc
{
  "platform": "AM4", "ddr": "DDR4",
  "status": "complete" | "partial",
  "slots": {
    "gpu" | "cpu" | "mobo" | "ram": one of
      {"source": "listing", "listing_id", "title", "url", "name", "delivered", "market", "expires_at", "cash", "qty", ...slot fields},
      {"source": "owned", "item_id", "name", "qty", "cash": 0.0, "opportunity_cost", "cost_known", "untested", ...slot fields},
      {"source": "missing", "target", "estimated_budget", "note", "name": null}
    // slot fields: ram -> ddr, ram_gb, sticks; cpu -> platform; mobo -> platform, chipset; gpu -> gpu_model
  },
  "owned_slots": [slot], "purchase_slots": [slot], "missing_slots": [slot],
  "listing_ids": [id], "owned_item_ids": [id],
  "fit": {
    "status": "fits" | "needs_verification",
    "verified": bool,
    "conflicts": [],
    "provisional": [{"kind": "bios" | "cpu_support" | "memory" | "psu" | "bench_test" | "other",
                     "constraint", "reason", "parts"}]
  },
  "considerations": [{"slot": "psu" | "case", "target", "estimated_cost", "owned_item_id", "owned_name", "note"}],
  "economics": {
    "cash_for_listings", "owned_opportunity_cost", "missing_slot_budget", "considerations_budget",
    "total_outlay",                       // listing cash + missing budgets + PSU/case budgets
    "sale_estimate": {"source", "reliable", "label", "conservative", "median", "sample_count", "days_to_sell"} | null,
    "expenses": local_flip.estimate_build_expenses(...) | null,
    "profit": number | null,
    "profit_status": "supported" | "incomplete_build" | "unsupported_sale_evidence" | "unknown_owned_cost",
    "unknown_cost_slots": [slot]
  }
}
```

Money values are dollars rounded to cents and computed in integer cents.

### What the fields promise

- `profit` is a number only when all four slots are filled, the sale source is `local_sales` or `operator_estimate`, and every owned part has a known cost. A static-table sale estimate gives `profit: null`.
- `fit.provisional` lists checks the plan could not confirm: BIOS support, DDR on dual-DDR boards, slot counts, PSU wattage and connectors, untested owned parts, and seller working claims. A build with provisional checks is not a confirmed fit.
- `missing` slots carry a budget from `local_flip.PART_COMPLETION_COSTS`. That budget is an estimate, not a listing.
- PSU and case appear only under `considerations`. They are never searched as listings and never allocated. A free owned PSU or case is named there but not reserved.

## Web wiring notes

- Pass the same listing objects the deal feed shows, so eligibility and expiry match the feed.
- `sold_builds=None` reads builds.json once per call (read-only). Pass rows you already loaded to skip that read.
- Cache the result no longer than the earliest `expires_at` across `recommendation.slots`.
- To act on a plan, call `stock.reserve(build_key, [{"id": item_id, "qty": slots.ram.qty}])` for owned slots. `recommend_build` never does this.
