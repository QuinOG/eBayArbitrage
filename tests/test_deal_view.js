// Checks the deal_decision display helpers in static/deal-view.js. Run: node tests/test_deal_view.js
const assert = require("assert");
global.window = {};
require("../static/deal-view.js");
const DV = window.DealView;

const NOW = Date.parse("2026-12-12T12:00:00Z");
const decision = (over = {}) => ({
  eligible: true,
  expires_at: "2026-12-12T12:30:00Z",
  reasons: [],
  market_cents: 20000,
  delivered_cents: 17000,
  max_delivered_cents: 18000,
  discount_pct: 15,
  sample_count: 9,
  condition_evidence: { status: "seller_claims_working", working: [{ source: "description", text: "Tested and working" }], faults: [] },
  ...over,
});

// Money is formatted from integer cents without float drift.
assert.strictEqual(DV.centsMoney(18001), "$180.01");
assert.strictEqual(DV.centsMoney(123456789), "$1,234,567.89");
assert.strictEqual(DV.centsMoney(-505), "-$5.05");
assert.strictEqual(DV.centsMoney(undefined), "—");
assert.strictEqual(DV.centsMoney(NaN), "—");

// Discount display: server value first, computed fallback second, floor so 9.99% never reads as 10%.
assert.strictEqual(DV.discountText(decision()), "15% below market");
assert.strictEqual(DV.discountText(decision({ discount_pct: 9.99 })), "9% below market");
assert.strictEqual(DV.discountText(decision({ discount_pct: undefined, delivered_cents: 18000 })), "10% below market");
assert.strictEqual(DV.discountText(decision({ discount_pct: -4.2 })), "5% above market");
assert.strictEqual(DV.discountText(null), "—");

// Live means eligible === true and an expiry strictly in the future.
assert.strictEqual(DV.isLive(decision(), NOW), true);
assert.strictEqual(DV.isLive(decision({ expires_at: "2026-12-12T12:00:00Z" }), NOW), false, "expiry at now is expired");
assert.strictEqual(DV.isLive(decision({ expires_at: "2026-12-12T11:59:59Z" }), NOW), false);
assert.strictEqual(DV.isLive(decision({ expires_at: undefined }), NOW), false, "missing expiry is never live");
assert.strictEqual(DV.isLive(decision({ expires_at: "not a date" }), NOW), false);
assert.strictEqual(DV.isLive(decision({ eligible: "true" }), NOW), false, "only boolean true counts");
assert.strictEqual(DV.isLive(decision({ eligible: false }), NOW), false);
assert.strictEqual(DV.isLive(null, NOW), false);

assert.strictEqual(DV.untilText(decision(), NOW), "Recheck in 30 min");
assert.strictEqual(DV.untilText(decision({ expires_at: "2026-12-12T15:00:00Z" }), NOW), "Recheck in 3 h");
assert.strictEqual(DV.untilText(decision({ expires_at: "2026-12-12T11:00:00Z" }), NOW), "Expired");

// Reason labels and price-data grouping.
assert.strictEqual(DV.reasonText("comps_stale"), "No recent comparable sale");
assert.strictEqual(DV.reasonText("brand_new_code"), "Brand new code");
assert.ok(DV.isPriceData("comps_insufficient"));
assert.ok(!DV.isPriceData("fault_reported"));
const reasons = DV.reasonList(decision({ reasons: ["fault_reported"], reason_details: [{ code: "fault_reported", message: "Says artifacts" }] }));
assert.deepStrictEqual(reasons, [{ code: "fault_reported", label: "Fault reported", detail: "Says artifacts" }]);

// Condition evidence accepts the dict form and a legacy string.
const ev = DV.evidence(decision());
assert.strictEqual(ev.label, "Seller says it works");
assert.strictEqual(ev.quotes[0].text, "Tested and working");
assert.strictEqual(DV.evidence(decision({ condition_evidence: "Used, working" })).label, "Used, working");
assert.strictEqual(DV.evidence({}).label, "No condition evidence");

// Qualified sales green check requires 5+ qualified sold comps (never active_bin).
assert.strictEqual(DV.isQualifiedSalesVerified(decision({ qualified_sales: 5, qualified_sales_verified: true })), true);
assert.strictEqual(DV.isQualifiedSalesVerified(decision({ qualified_sales: 4, qualified_sales_verified: false })), false);
assert.strictEqual(DV.isQualifiedSalesVerified(decision({ qualified_sales: undefined, sample_count: 8, market: { source: "active_bin" } })), false);
assert.ok(DV.qualifiedCheckHtml(decision({ qualified_sales: 7, qualified_sales_verified: true })).includes("qualified-check"));
assert.strictEqual(DV.qualifiedCheckHtml(decision({ qualified_sales: 4, qualified_sales_verified: false })), "");

// The evaluator card states the verdict and escapes seller text.
assert.ok(DV.decisionCard(decision(), NOW).includes("Meets the deal rule"));
assert.ok(DV.decisionCard(decision({ expires_at: "2026-12-12T11:00:00Z" }), NOW).includes("Expired"));
const rejected = DV.decisionCard(decision({
  eligible: false,
  reasons: ["discount_below_minimum"],
  condition_evidence: { status: "seller_claims_working", working: [{ text: "<img src=x onerror=alert(1)>" }] },
}), NOW);
assert.ok(rejected.includes("Not a deal"));
assert.ok(rejected.includes("Discount below the minimum"));
assert.ok(!rejected.includes("<img"), "seller quote is escaped");
assert.ok(DV.decisionCard(null, NOW).includes("No deal check"));
console.log("ok");
