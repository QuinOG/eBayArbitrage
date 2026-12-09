// Pure calculations shared by the desk and its checks. All amounts are USD.
(function (root) {
  const cents = n => Math.round((n + Number.EPSILON) * 100) / 100;
  const floor = n => Math.floor((n + 1e-8) * 100) / 100;
  function amount(value, label, optional = false) {
    if (value === "" || value == null) {
      if (optional) return null;
      throw new Error(`Enter ${label}.`);
    }
    if (typeof value !== "number" && typeof value !== "string") throw new Error(`${label} must be a number.`);
    const n = Number(value);
    if (!Number.isFinite(n) || n < 0 || n > 10000000) throw new Error(`${label} must be between 0 and 10,000,000.`);
    return n;
  }
  function calculate(fields) {
    const get = key => amount(fields[key], key.replaceAll("_", " "));
    const price = get("price"), shipping = get("shipping"), repairs = get("repairs"), pickup = get("pickup");
    const taxRate = get("tax_rate") / 100;
    if (taxRate > 1) throw new Error("Tax rate must be 100% or less.");
    const budget = amount(fields.budget, "your all-in budget", true);
    const target = get("target");
    const taxShipping = fields.tax_shipping ? shipping * taxRate : 0;
    const fixed = shipping + repairs + pickup + taxShipping;
    const tax = cents(price * taxRate + taxShipping);
    const allIn = cents(price + shipping + repairs + pickup + tax);
    const affordable = budget == null ? null : floor((budget - fixed) / (1 + taxRate));
    function exit(prefix, gross) {
      const rate = get(prefix + "_fee") / 100;
      if (rate > 1) throw new Error("Selling fee rate must be 100% or less.");
      const fees = gross == null ? null : cents(gross * rate + get(prefix + "_fixed"));
      const ship = get(prefix + "_ship");
      const net = gross == null ? null : cents(gross - fees - ship);
      const ceiling = net == null ? null : floor((net - target - fixed) / (1 + taxRate));
      return { gross, fees, shipping: ship, net, profit: net == null ? null : cents(net - allIn), ceiling };
    }
    const partValues = fields.part_values.map(v => amount(v, "part resale estimate", true));
    const partGross = partValues.some(v => v != null) ? cents(partValues.reduce((sum, v) => sum + (v ?? 0), 0)) : null;
    const whole = exit("whole", amount(fields.whole_resale, "whole resale estimate", true));
    const parts = exit("parts", partGross);
    const chosen = fields.strategy === "parts" ? parts : whole;
    const limits = [affordable, fields.intent === "flip" ? chosen.ceiling : null].filter(v => v != null);
    const ceiling = limits.length && (fields.intent !== "flip" || chosen.ceiling != null) ? Math.min(...limits) : null;
    return {price, shipping, repairs, pickup, tax, taxRate, fixed: cents(fixed), allIn, affordable, whole, parts,
            target, ceiling, budget, chosen, omittedParts: partValues.filter(v => v == null).length};
  }
  function firmReply(text) {
    const cleaned = text.toLowerCase().replace(/\b(?:not|isn't|is not)\s+firm\b/g, "");
    return /\bfirm\b|\bnon[ -]?negotiable\b|\bno (?:offers|negotiation|haggling)\b/.test(cleaned);
  }
  function decision(calc, analysis, reply, sellerPrice, firm) {
    const pending = analysis.unknowns.length > 0;
    const unresolved = analysis.questions || [];
    const price = sellerPrice === "" || sellerPrice == null ? calc.price : amount(sellerPrice, "seller counter price");
    const isFirm = firm || firmReply(reply || "");
    const ceiling = calc.ceiling;
    let action, reason, draft;
    const needsPriceConfirmation = reply && (sellerPrice === "" || sellerPrice == null) &&
      /\$\s*\d|\b\d+(?:\.\d{1,2})?\s*(?:dollars|USD|(?:is\s+)?firm)\b|\b(?:do|take|want|price|offer|for)\s*\$?\s*\d|^\s*\d+(?:\.\d{1,2})?\s*$/i.test(reply);
    if (needsPriceConfirmation) {
      action = "Confirm the counter price";
      reason = "Enter the seller's counter in the price field. Numbers in reply text never replace a confirmed price.";
      draft = "Thanks. Could you confirm your current asking price and whether it is firm? I'd also like to confirm the model and test it before any agreement.";
    } else if (ceiling == null) {
      action = "Set a price limit";
      reason = "Enter an all-in budget for an upgrade, or resale estimates for the selected flip strategy.";
      draft = "Thanks. I'd like to confirm the specification and condition before discussing a price.";
    } else if (ceiling < 0) {
      action = "Pass at these costs";
      reason = "The costs and target leave no viable offer, even at a zero purchase price.";
      draft = "Thanks for your time. I'll pass on this one.";
    } else if (price > ceiling && isFirm) {
      action = "Pass on the firm price";
      reason = "The seller's firm price exceeds your private ceiling. Do not raise it to match the counter.";
      draft = "Thanks for confirming. I'll pass at that price. Good luck with the sale.";
    } else if (pending) {
      action = "Ask for the missing specs";
      reason = "The estimate depends on unverified parts. Get the details before making an offer.";
      draft = "Thanks. Before discussing a price, could you confirm the details below?\n" + unresolved.map(q => "- " + q).join("\n");
    } else if (price > ceiling) {
      const offer = Math.max(0, Math.floor(ceiling / 5) * 5);
      action = "Counter below the limit";
      reason = "The counter is too high. This draft stays within your ceiling and keeps testing as a condition.";
      draft = `Thanks. Would you consider $${offer} after I confirm the model and see it pass the agreed tests? No commitment until inspection.`;
    } else {
      action = "Arrange a test";
      reason = "The price fits your limit. Confirm compatibility and condition before agreeing to buy.";
      draft = "Thanks. The price looks workable, subject to confirming the model and testing. Can we arrange a time with power available to inspect it before any agreement or payment?";
    }
    if (reply && !/pass/i.test(action) && !pending && ceiling != null && ceiling >= 0) {
      draft += "\n" + (unresolved[unresolved.length - 1] || "Please confirm any faults or repairs.");
    }
    return {action, reason, draft, isFirm, price};
  }
  function firstMessage(analysis) {
    return "Hi, is this still available? Before discussing a price, could you help confirm a few details?\n" +
      analysis.questions.map(q => "- " + q).join("\n");
  }
  root.DealMath = {amount, calculate, decision, firstMessage, firmReply};
  if (typeof module !== "undefined") module.exports = root.DealMath;
})(typeof window !== "undefined" ? window : globalThis);
