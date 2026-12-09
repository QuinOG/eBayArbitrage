const assert = require("assert");
const {calculate, decision, firmReply, firstMessage} = require("../static/desk-model.js");
const fields = {price:400, shipping:0, repairs:30, pickup:20, tax_rate:0, tax_shipping:true,
  budget:450, target:100, intent:"flip", strategy:"whole", whole_resale:650, whole_fee:10,
  whole_fixed:5, whole_ship:40, parts_fee:10, parts_fixed:6, parts_ship:50,
  part_values:[230,100,70,40,40,20]};
const vague = {unknowns:["cpu","gpu"], questions:["What is the full CPU model?", "Can we test before payment?"]};
const gpu = {unknowns:[], questions:["Confirm the exact card variant?", "Can we test before payment?"]};
const c = calculate(fields);
assert.strictEqual(c.allIn, 450);
assert.strictEqual(c.whole.net, 540);
assert.strictEqual(c.whole.profit, 90);
assert.strictEqual(c.whole.ceiling, 390);
assert.strictEqual(c.ceiling, 390);
assert.strictEqual(c.parts.gross, 500);
assert.strictEqual(c.parts.net, 394);
assert.strictEqual(c.parts.ceiling, 244);
assert.strictEqual(decision(c, vague, "", "", false).action, "Ask for the missing specs");
assert.ok(!firstMessage(vague).includes("390"));
assert.ok(!decision(c, vague, "", "", false).draft.includes("390"));
const g = calculate({...fields, price:200, shipping:0, repairs:0, pickup:10, budget:200, intent:"upgrade"});
assert.strictEqual(g.ceiling, 190);
const counter = decision(g, gpu, "Can do $230, not firm", 230, false);
assert.strictEqual(counter.action, "Counter below the limit");
assert.ok(counter.draft.includes("$190"));
assert.ok(!counter.draft.includes("budget") && !counter.draft.includes("ceiling"));
const firm = decision(g, gpu, "230 is firm", 230, false);
assert.strictEqual(firm.action, "Pass on the firm price");
assert.ok(!firm.draft.includes("190"));
assert.strictEqual(firmReply("not firm"), false);
assert.strictEqual(firmReply("price is non-negotiable"), true);
assert.strictEqual(decision(g, gpu, "", 180, false).action, "Arrange a test");
assert.strictEqual(decision(g, gpu, "I can do $230", "", false).action, "Confirm the counter price");
assert.strictEqual(decision(g, gpu, "230 firm", "", false).action, "Confirm the counter price");
assert.strictEqual(decision(g, gpu, "It is a 3060 12GB", "", false).action, "Counter below the limit");
assert.strictEqual(calculate({...fields, intent:"upgrade", budget:""}).ceiling, null);
assert.strictEqual(calculate({...fields, whole_resale:""}).ceiling, null);
assert.strictEqual(calculate({...fields, part_values:["","","","","",""]}).parts.net, null);
assert.strictEqual(calculate({...fields, part_values:[0,"","","","",""]}).parts.gross, 0);
assert.strictEqual(decision(calculate({...fields, whole_resale:0}), gpu, "", "", false).action, "Pass at these costs");
assert.strictEqual(calculate({...fields, budget:300}).ceiling, 250);
for (const invalid of [NaN, Infinity, -1, "oops", 10000001]) {
  assert.throws(() => calculate({...fields, price:invalid}));
}
assert.throws(() => calculate({...fields, whole_fee:101}));
assert.throws(() => calculate({...fields, tax_rate:101}));
// Verify the rounded-down ceiling meets the target with taxable shipping and fees.
for (const tax of [0, 6.5, 7.5, 20]) {
  const input = {...fields, shipping:12.95, tax_rate:tax, budget:""};
  const result = calculate(input);
  const atCeiling = calculate({...input, price:result.ceiling});
  assert.ok(atCeiling.whole.profit >= 100, `${tax}: ${atCeiling.whole.profit}`);
}
console.log("Desk math, privacy, counteroffers and validation: passed");
