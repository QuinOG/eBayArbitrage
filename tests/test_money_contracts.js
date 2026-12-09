const assert = require("node:assert/strict");
const {calculate, decision} = require("../static/desk-model.js");
const base = {price:100, shipping:10, repairs:20, pickup:5, tax_rate:10, tax_shipping:true,
  budget:200, target:50, intent:"flip", strategy:"whole", whole_resale:300, whole_fee:10,
  whole_fixed:5, whole_ship:15, parts_fee:10, parts_fixed:5, parts_ship:15, part_values:[100,200]};
const c = calculate(base);
// Independent worked example: acquisition 100+10+20+5+11=146; exit 300-30-5-15=250.
assert.equal(c.allIn,146);
assert.equal(c.whole.net,250);
assert.equal(c.whole.profit,104);
assert.equal(c.ceiling,149.09); // Budget binds: (200-36)/1.10, rounded down.
assert.equal(calculate({...base,tax_shipping:false}).allIn,145);
assert.equal(calculate({...base,whole_fee:100}).whole.net,-20);
for (const key of ["price","shipping","tax_rate","budget","whole_resale","whole_fee"]) {
  assert.throws(() => calculate({...base,[key]:true}), `${key} must not turn true into $1`);
}
// Forward verification of ceilings, across shipping tax, strategy, fee and tax boundaries.
let cases=0;
for (const tax_rate of [0,7.5,10,100]) for (const tax_shipping of [false,true]) {
  for (const strategy of ["whole","parts"]) for (const whole_fee of [0,10,100]) {
    const f={...base,tax_rate,tax_shipping,strategy,whole_fee,parts_fee:whole_fee};
    const result=calculate(f);
    if (result.ceiling >= 0) {
      const at=calculate({...f,price:result.ceiling});
      assert.ok(at.allIn<=200,`budget exceeded: ${JSON.stringify(f)}`);
      assert.ok(at.chosen.profit>=50,`profit target missed: ${JSON.stringify(f)}`);
    }
    const expense=calculate({...f,repairs:21});
    assert.equal(Math.round(expense.chosen.profit*100), Math.round(result.chosen.profit*100)-100);
    cases++;
  }
}
const complete={unknowns:[],questions:["Can we test before payment?"]};
const unknown={unknowns:["gpu"],questions:["Which exact GPU?"]};
const rows=[
  [180,false,complete,"Arrange a test"], [190,false,complete,"Arrange a test"],
  [191,false,complete,"Counter below the limit"], [191,true,complete,"Pass on the firm price"],
  [180,true,complete,"Arrange a test"], [190,true,complete,"Arrange a test"],
  [180,false,unknown,"Ask for the missing specs"], [191,false,unknown,"Ask for the missing specs"],
  [191,true,unknown,"Pass on the firm price"],
];
for (const [price,firm,analysis,expected] of rows) {
  const result=decision({...c,ceiling:190},analysis,"",price,firm);
  assert.equal(result.action,expected);
  assert.doesNotMatch(result.draft,/ceiling|my budget|maximum/i);
}
assert.equal(decision({...c,ceiling:null},complete,"","",false).action,"Set a price limit");
assert.equal(decision({...c,ceiling:-.01},complete,"","",false).action,"Pass at these costs");
console.log(`Money contracts: ${cases} cost combinations and ${rows.length+2} decision cases passed.`);
