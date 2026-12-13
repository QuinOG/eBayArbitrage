// Shared display helpers for listing.deal_decision, used by the scanner feed and the evaluator.
// Pure functions only, so tests/test_deal_view.js can run them in Node.
(function (root) {
  const REASONS = {
    shipping_unknown: "Shipping cost unknown",
    no_market_data: "No dated sold prices",
    comps_insufficient: "Too few comparable sales",
    comps_stale: "No recent comparable sale",
    comps_too_dispersed: "Sold prices vary too widely",
    discount_below_minimum: "Discount below the minimum",
    working_evidence_missing: "Seller does not say it works",
    fault_reported: "Fault reported",
    untested: "Untested",
    details_missing: "Listing details not loaded",
    condition_not_used: "Not a used item",
    specialist_listing_type: "Whole PC or combo",
    variant_unknown: "Exact model unknown",
    multiple_parts: "More than one part",
    lot_or_quantity: "Lot or multiple units",
    not_fixed_price: "Not fixed price",
    variation_listing: "Multi-variation listing",
    recent_prices_erase_discount: "Recent sales erase the discount",
  };
  const PRICE_DATA = ["no_market_data", "comps_insufficient", "comps_stale", "comps_too_dispersed"];
  const EVIDENCE = {
    seller_claims_working: "Seller says it works",
    fault_reported: "Fault reported",
    untested: "Untested",
    no_working_claim: "No working claim",
    details_missing: "Details not loaded",
  };

  function esc(text) {
    return String(text ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function reasonText(code) {
    if (REASONS[code]) return REASONS[code];
    const s = String(code || "").replace(/_/g, " ").trim();
    return s ? s[0].toUpperCase() + s.slice(1) : "Unknown reason";
  }

  const isPriceData = code => PRICE_DATA.includes(code);

  function centsMoney(cents) {
    if (typeof cents !== "number" || !Number.isFinite(cents)) return "—";
    const sign = cents < 0 ? "-" : "";
    const abs = Math.abs(Math.round(cents));
    return `${sign}$${Math.floor(abs / 100).toLocaleString("en-US")}.${String(abs % 100).padStart(2, "0")}`;
  }

  // Display only. Eligibility comes from the server's integer-cents rule, never from this number.
  function discountPct(decision) {
    if (!decision) return null;
    if (typeof decision.discount_pct === "number" && Number.isFinite(decision.discount_pct)) return decision.discount_pct;
    const m = decision.market_cents, d = decision.delivered_cents;
    return typeof m === "number" && m > 0 && typeof d === "number" ? ((m - d) / m) * 100 : null;
  }

  function discountText(decision) {
    const pct = discountPct(decision);
    if (pct === null) return "—";
    return pct >= 0 ? `${Math.floor(pct)}% below market` : `${Math.ceil(-pct)}% above market`;
  }

  function qualifiedSalesCount(decision) {
    if (!decision) return 0;
    if (typeof decision.qualified_sales === "number" && Number.isFinite(decision.qualified_sales)) {
      return decision.qualified_sales;
    }
    const market = decision.market;
    if (market && typeof market.qualified_sales === "number" && Number.isFinite(market.qualified_sales)) {
      return market.qualified_sales;
    }
    if (market && market.source === "active_bin") return 0;
    return typeof decision.sample_count === "number" && Number.isFinite(decision.sample_count) ? decision.sample_count : 0;
  }

  function isQualifiedSalesVerified(decision) {
    if (!decision) return false;
    if (typeof decision.qualified_sales_verified === "boolean") return decision.qualified_sales_verified;
    return qualifiedSalesCount(decision) >= 5;
  }

  function qualifiedCheckHtml(decision) {
    if (!isQualifiedSalesVerified(decision)) return "";
    const n = qualifiedSalesCount(decision);
    const tip = `${n} qualified sales (5+ sold comps within -50% to +100% of median)`;
    return `<span class="qualified-check" title="${esc(tip)}" aria-label="${esc(tip)}"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5 6.5 11.5 12.5 4.5"/></svg></span>`;
  }

  function expiresAt(decision) {
    const t = decision && typeof decision.expires_at === "string" ? Date.parse(decision.expires_at) : NaN;
    return Number.isFinite(t) ? t : null;
  }

  // A decision the page may still show as a deal: eligible and not past its expiry.
  function isLive(decision, now = Date.now()) {
    const t = expiresAt(decision);
    return !!decision && decision.eligible === true && t !== null && t > now;
  }

  function untilText(decision, now = Date.now()) {
    const t = expiresAt(decision);
    if (t === null) return "No expiry";
    const mins = Math.round((t - now) / 60000);
    if (mins <= 0) return "Expired";
    if (mins < 60) return `Recheck in ${mins} min`;
    return `Recheck in ${Math.round(mins / 60)} h`;
  }

  function evidence(decision) {
    const ev = decision && decision.condition_evidence;
    if (!ev) return { status: "", label: "No condition evidence", quotes: [], faults: [] };
    if (typeof ev === "string") return { status: "", label: ev, quotes: [], faults: [] };
    const quotes = (Array.isArray(ev.working) ? ev.working : []).map(q => (typeof q === "string" ? { text: q } : q)).filter(q => q && q.text);
    const faults = (Array.isArray(ev.faults) ? ev.faults : []).map(q => (typeof q === "string" ? { text: q } : q)).filter(q => q && q.text);
    return { status: ev.status || "", label: EVIDENCE[ev.status] || reasonText(ev.status), quotes, faults, note: ev.note || "" };
  }

  function reasonList(decision) {
    if (!decision) return [];
    const details = Array.isArray(decision.reason_details) ? decision.reason_details : [];
    const byCode = Object.fromEntries(details.filter(r => r && r.code).map(r => [r.code, r.message]));
    return (Array.isArray(decision.reasons) ? decision.reasons : []).map(code => ({ code, label: reasonText(code), detail: byCode[code] || "" }));
  }

  // The evaluator's verdict card: the same rule the feed applies, including why a listing was rejected.
  function decisionCard(decision, now = Date.now()) {
    if (!decision) {
      return `<div class="verdict-card decision-card"><h3>Deal rule</h3><p class="hint">No deal check for this listing. The scanner checks used GPUs, CPUs, motherboards and RAM kits sold at a fixed price.</p></div>`;
    }
    const live = isLive(decision, now);
    const ev = evidence(decision);
    const reasons = reasonList(decision);
    const sample = typeof decision.sample_count === "number" ? `${decision.sample_count} sold` : "no sales";
    const head = live
      ? `<p class="decision-verdict is-eligible"><strong>Meets the deal rule</strong><span>${esc(discountText(decision))}${qualifiedCheckHtml(decision)}</span></p>`
      : decision.eligible === true
        ? `<p class="decision-verdict is-expired"><strong>Expired</strong><span>Reload to recheck price and availability</span></p>`
        : `<p class="decision-verdict is-rejected"><strong>Not a deal</strong><span>Would not appear in the scanner</span></p>`;
    const assumptions = decision.cost && Array.isArray(decision.cost.assumptions) && decision.cost.assumptions.length
      ? `<ul class="decision-notes">${decision.cost.assumptions.map(a => `<li>${esc(a)}</li>`).join("")}</ul>` : "";
    return `<div class="verdict-card decision-card">
      <h3>Deal rule</h3>
      ${head}
      <dl class="decision-figures">
        <div><dt>Delivered</dt><dd class="num">${centsMoney(decision.delivered_cents)}</dd></div>
        <div><dt>Used market</dt><dd class="num">${centsMoney(decision.market_cents)}<small>${esc(sample)}</small></dd></div>
        <div><dt>Limit</dt><dd class="num">${centsMoney(decision.max_delivered_cents)}</dd></div>
        <div><dt>Condition</dt><dd>${esc(ev.label)}</dd></div>
      </dl>
      ${ev.quotes.length ? `<blockquote class="decision-quote">${esc(ev.quotes[0].text)}</blockquote>` : ""}
      ${reasons.length ? `<ul class="decision-reasons">${reasons.map(r => `<li><strong>${esc(r.label)}</strong>${r.detail ? ` ${esc(r.detail)}` : ""}</li>`).join("")}</ul>` : ""}
      ${assumptions}
    </div>`;
  }

  root.DealView = {
    REASONS, reasonText, isPriceData, centsMoney, discountPct, discountText,
    qualifiedSalesCount, isQualifiedSalesVerified, qualifiedCheckHtml,
    expiresAt, isLive, untilText, evidence, reasonList, decisionCard, esc,
  };
})(typeof window !== "undefined" ? window : globalThis);
