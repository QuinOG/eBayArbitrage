// The scanner deal feed with a stubbed /api/deals payload: live deals render, expired ones drop out.
const { test, expect } = require("./fixtures");

function payload(minutesLeft) {
  const now = Date.now();
  const deal = (id, title, delivered, market, mins, extra = {}) => ({
    item_id: id, title, search: "GPU", condition: "Used", price: delivered / 100, shipping: 0,
    listing_url: `https://www.ebay.com/itm/${id}`, created: new Date(now).toISOString(),
    deal_decision: {
      version: "deal-gate-1", eligible: true, reasons: [],
      expires_at: new Date(now + mins * 60000).toISOString(),
      market_cents: market, delivered_cents: delivered, max_delivered_cents: Math.floor(market * 0.9),
      min_discount_pct: 10, discount_pct: ((market - delivered) / market) * 100, sample_count: 12,
      condition_evidence: { status: "seller_claims_working", working: [{ source: "description", text: "Tested <b>working</b>" }], faults: [] },
      cost: { price_cents: delivered, shipping_cents: 0, tax_cents: 0, delivered_cents: delivered, assumptions: ["Tax not charged"] },
    },
    ...extra,
  });
  return {
    listings: [
      deal("111", "RTX 3060 12GB deep discount", 15000, 25000, 30),
      deal("222", "RTX 3070 shelf match", 22000, 25000, minutesLeft, { inventory_reasons: ["Fills the GPU slot for your AM4 build"] }),
    ],
    errors: [], scanned_at: now / 1000, min_discount_pct: 10, decision_ttl_minutes: 30,
    searches: ["GPU"], coverage: [], api_usage: { calls: 5, daily_limit: 4500 },
    diagnostics: { scanned: 40, eligible: 2, rejected: 30, expired: 0, undecided: 0, auctions: 8, no_price_data: 12,
      by_reason: { comps_insufficient: 12, untested: 18 } },
    feed: { state: "deals", message: "" },
    monitoring: { status: "stale", issues: [], heartbeat_age_s: 7200 },
    pricing: { models: 20, credible: 6, not_credible: 14, by_reason: {} },
    cached: true, stale: false,
  };
}

test("live deals render with cost, market and evidence, ranked by shelf match", async ({ page }) => {
  await page.route("**/api/deals**", route => route.fulfill({ json: payload(30) }));
  await page.goto("/scanner/advanced");
  const cards = page.locator("#deals-container article.deal-card");
  await expect(cards).toHaveCount(2);
  await expect(cards.first()).toContainText("RTX 3070 shelf match");
  await expect(cards.first()).toContainText("Fits your shelf");
  const deep = cards.filter({ hasText: "RTX 3060" });
  await expect(deep).toContainText("40% below market");
  await expect(deep).toContainText("$150.00");
  await expect(deep).toContainText("$250.00");
  // Seller text is shown as text.
  await deep.getByText("Condition: Seller says it works").click();
  await expect(deep).toContainText("Tested <b>working</b>");
  await expect(page.locator("#kpi-monitor")).toHaveText("Stopped");
  await expect(page.locator("#monitor-warning")).toContainText("Monitoring stopped");
  await page.locator("#scan-details-toggle").click();
  await expect(page.locator("#decision-diagnostics")).toContainText("Too few comparable sales");

  // A stricter minimum discount hides the 12% deal.
  await page.locator("#filters-toggle").click();
  await page.locator("#min_discount").selectOption("20");
  await page.keyboard.press("Escape");
  await expect(cards).toHaveCount(1);
});

test("a deal whose decision has expired is not shown", async ({ page }) => {
  await page.route("**/api/deals**", route => route.fulfill({ json: payload(-1) }));
  await page.goto("/scanner/advanced");
  await expect(page.locator("#deals-container article.deal-card")).toHaveCount(1);
  await expect(page.locator("#deals-container")).not.toContainText("RTX 3070");
});
