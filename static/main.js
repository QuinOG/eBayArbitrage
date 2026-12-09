document.addEventListener("DOMContentLoaded", async function () {
  const $ = id => document.getElementById(id);
  const { esc, money, safeUrl, icon, empty, imageUrl } = window.Parts;
  const loadingScreen = $("loading");
  const hero = $("hero");
  const overview = $("overview");
  const chart = $("chart");
  const tip = $("chart-tip");
  const container = $("deals-container");
  const nearContainer = $("near-container");
  const dealsCount = $("deals-count");
  const resultsHead = $("results-head");
  const summary = $("summary");
  const errorsBox = $("errors");
  const searchFilters = $("search-filters");
  const searchBox = $("deal-search");
  const minProfitSelect = $("min_profit");
  const sortSelect = $("sort_by");
  const filtersToggle = $("filters-toggle");
  const filtersPanel = $("filters-panel");

  // On/off filters in the Filters menu, with their defaults.
  const TOGGLE_DEFAULTS = {
    min_spec_only: true, hide_hc_loss: true, hide_low: false, flip_only: false,
    shelf_only: false, show_near: true, show_dismissed: false,
  };
  const toggle = id => $(id) && $(id).checked;

  const STRATEGY = { parts: "Resell parts", flip: "Build & flip PC" };
  const NEAR_PAGE = 24;

  let listings = [];
  let triageState = { dismissed: {}, bought: {} };
  let configMin = 20;
  let configFlipMin = 120;
  let maxHighConfLoss = -10;
  let pool = [];          // listings that pass every filter: deals and near misses
  let scannedAt = new Date();
  let firstRender = true;
  let nearLimit = NEAR_PAGE;
  let allSearchesWereOn = true;
  const targets = { parts: null, flip: null };

  const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* storage blocked */ } },
  };
  let view = store.get("scanner-view") === "table" ? "table" : "grid";
  let strategy = store.get("scanner-strategy") === "flip" ? "flip" : "parts";

  // A cost line: "-$60.00", or "$0.00" when there is nothing to subtract.
  const cost = n => (n ? money(-n) : money(0));
  const allIn = d => d.price + d.shipping + d.tax;
  const signed = n => (n > 0 ? "+" : "") + money(n);
  const flipOf = d => (d.local_flip && d.local_flip.applicable ? d.local_flip : null);
  const maxItemOf = lf => (lf ? (lf.max_item_price ?? lf.max_buy_price) : 0);

  // ------------------------------------------------------------------
  // Strategy and targets
  // ------------------------------------------------------------------

  // The figure a listing is judged by. With "Build & flip" chosen, a listing that has no
  // flip estimate falls back to reselling its parts, against the parts target.
  function primary(d) {
    const lf = flipOf(d);
    if (strategy === "flip" && lf) return { kind: "flip", profit: lf.local_profit };
    return { kind: "parts", profit: d.profit };
  }

  const defaultTarget = kind => (kind === "flip" ? configFlipMin : configMin);
  function targetFor(kind) {
    if (kind === strategy) {
      const v = parseFloat(minProfitSelect.value);
      return Number.isFinite(v) ? v : defaultTarget(kind);
    }
    return targets[kind] ?? defaultTarget(kind);
  }

  const isDeal = d => { const p = primary(d); return p.profit >= targetFor(p.kind); };
  const isPartsDeal = d => d.profit >= targetFor("parts");

  function drawTargetOptions() {
    const base = strategy === "flip" ? [200, 150, 120, 100, 75, 50] : [20, 15, 10, 5, 0];
    const values = [...new Set([defaultTarget(strategy), ...base])].sort((a, b) => b - a);
    const chosen = targets[strategy] ?? defaultTarget(strategy);
    minProfitSelect.innerHTML = values.map(v => `<option value="${v}">$${v}</option>`).join("");
    minProfitSelect.value = String(chosen);
    $("target-note").textContent = strategy === "flip"
      ? `Flip estimates at or above the target count as deals. Listings without one use your $${targetFor("parts")} parts target.`
      : "Listings at or above the target count as deals. The rest are near misses.";
  }

  function setStrategy(next, rerender = true) {
    targets[strategy] = parseFloat(minProfitSelect.value);
    strategy = next === "flip" ? "flip" : "parts";
    store.set("scanner-strategy", strategy);
    document.querySelectorAll("[data-strategy]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.strategy === strategy)));
    drawTargetOptions();
    if (rerender && listings.length) refilter();
  }

  // ------------------------------------------------------------------
  // Listing cards and table rows
  // ------------------------------------------------------------------

  function line(label, value, cls = "", sw = "") {
    return `
      <li class="${cls}">
        <span class="l-name">${sw ? `<i class="sw seg-${sw}"></i>` : ""}${label}</span>
        <span class="l-dots"></span>
        <span class="l-val">${value}</span>
      </li>`;
  }

  function partLine(p) {
    let source = p.kind;
    if (p.kind === "fallback") source = `fallback: ${p.priced_as}`;
    const high = p.confidence === "high" || p.confidence === "medium";
    const data = p.kind === "no data"
      ? "no sold data"
      : p.kind === "active_bin"
        ? `${p.sales} active BIN · ${p.confidence} · strict floor`
        : `${p.sales} sold · ${p.confidence} · ${source}`;
    return `
      <li class="part ${high ? "" : "low-row"}">
        <span class="l-name">${esc(p.model)}<small>${esc(p.name)} · ${esc(data)}</small></span>
        <span class="l-dots"></span>
        <span class="l-val">${money(p.value)}</span>
      </li>`;
  }

  function roiText(d, kind) {
    if (kind === "flip") { const lf = flipOf(d); return lf && lf.local_roi_pct != null ? `${Math.round(lf.local_roi_pct)}%` : "—"; }
    return allIn(d) > 0 ? `${Math.round((d.profit / allIn(d)) * 100)}%` : "—";
  }

  // Profit tone: a confident gain over target is the only emerald number. A thin-comp estimate
  // drops to secondary text with an approximate sign, so a large guess never outshouts a solid deal.
  function profitView(d, amount, kind) {
    if (amount < 0) return { cls: amount <= -5 ? "is-loss" : "is-speculative", text: money(amount) };
    if (d.confidence === "low") return { cls: "is-speculative", text: "≈ " + signed(amount) };
    return { cls: amount >= targetFor(kind) ? "is-gain" : "is-flat", text: signed(amount) };
  }

  function confidence(d) {
    return d.confidence === "low"
      ? `<span class="confidence low" title="Thin comparable sales, a missing part or a listing risk">Low confidence</span>`
      : `<span class="confidence" title="Every part priced from solid comparable data">High confidence</span>`;
  }

  function media(d, size, cls) {
    const src = imageUrl(d.image_url, size);
    return src
      ? `<img src="${src}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">`
      : `<span class="${cls}">${icon(d.search)}</span>`;
  }

  const matchReasons = d => (Array.isArray(d.inventory_reasons) && d.inventory_reasons.length ? d.inventory_reasons : null);

  function cardClasses(d) {
    return [isDeal(d) ? "deal-card" : "no-deal-card", d.confidence === "low" ? "low-card" : "", d.profit < 0 ? "loss" : ""].join(" ");
  }

  function triageButtons(d) {
    const hidden = isListingHidden(d);
    return `
      <button type="button" class="card-triage-btn bought-btn btn-icon" data-key="${d._key}" aria-label="Bought" title="Bought: move its parts into Inventory">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>
      </button>
      <button type="button" class="card-triage-btn dismiss-btn btn-icon" data-key="${d._key}" aria-label="${hidden ? "Restore" : "Dismiss"}" title="${hidden ? "Restore" : "Dismiss"}">
        ${hidden
          ? `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>`
          : `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>`}
      </button>`;
  }

  // The strategy not used for the headline, shown as a labeled second opportunity.
  function altStrategy(d, kind) {
    const lf = flipOf(d);
    if (!lf) {
      return strategy === "flip"
        ? `<div class="alt-strategy is-na"><span>${STRATEGY.flip}</span><span>No estimate</span></div>`
        : "";
    }
    const other = kind === "flip" ? "parts" : "flip";
    const amount = other === "flip" ? lf.local_profit : d.profit;
    const v = profitView(d, amount, other);
    return `<div class="alt-strategy"><span>${STRATEGY[other]}</span><strong class="${v.cls}">${v.text}</strong></div>`;
  }

  // Everything behind the build-and-flip estimate, folded under the card.
  function flipPlan(d) {
    const lf = flipOf(d);
    const reasons = matchReasons(d);
    if (!lf && !reasons) return "";
    const sale = lf ? `${money(lf.est_local_sale)}<small>${lf.sale_source === "calibrated" ? `${lf.real_sales_count || 0} local sales` : "baseline estimate"}</small>` : "";
    const missing = lf && (lf.missing_for_build || []).length
      ? `<p class="fold-label">Still to buy</p><ul class="plain-list">${lf.missing_for_build.map(m => `<li><span>${esc(m.label)}</span><span>${money(m.est_cost)}</span></li>`).join("")}</ul>`
      : "";
    const shelf = reasons
      ? `<p class="fold-label">${d.completes_build ? "Completes a build from your shelf" : "Matches your shelf"}</p><ul class="plain-list">${reasons.map(r => `<li><span>${esc(r)}</span></li>`).join("")}${typeof d.shelf_local_profit === "number" ? `<li><span>Net using your shelf parts</span><span>${signed(d.shelf_local_profit)}</span></li>` : ""}</ul>`
      : "";
    const lines = lf ? `
      <ul class="lines">
        ${line("Target build", esc(`${lf.target_platform || "PC"} + ${lf.target_gpu || "GPU"}`))}
        ${line("Est. local sale", sale)}
        ${line("Parts to finish", money(lf.completion_cost || 0))}
        ${line("All-in build cost", money(lf.total_build_cost || 0))}
        ${line("Net after build", signed(lf.local_profit), "total")}
        ${line("Return", lf.local_roi_pct != null ? `${Math.round(lf.local_roi_pct)}%` : "—", "margin")}
        ${line("Max buy price", money(maxItemOf(lf)), "sub")}
        ${line("Suggested offer", money(lf.max_offer_price || 0))}
        ${line("Headroom at asking", signed(typeof lf.headroom === "number" ? lf.headroom : maxItemOf(lf) - d.price))}
      </ul>` : "";
    return `<details class="breakdown flip-plan"><summary>${lf ? "Flip plan" : "Shelf match"}</summary>${lines}${missing}${shelf}</details>`;
  }

  function createCard(d, near) {
    const wrap = document.createElement("div");
    wrap.className = "receipt-wrap";
    const low = d.confidence === "low";
    const parts = d.parts.length
      ? d.parts.map(partLine).join("")
      : `<li class="part"><span class="l-name unknown">No parts identified</span></li>`;
    // Notes stay folded so cards are quick to scan. A low-confidence deal opens them.
    const flags = d.flags.length
      ? `<details class="notes"${low && isDeal(d) && !near ? " open" : ""}>
           <summary>${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}</summary>
           <ul class="flags">${d.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul>
         </details>`
      : "";
    const meta = [d.condition, d.post_date, d.best_offer ? "Best Offer" : ""].filter(Boolean).map(esc).join(" · ");
    const margin = d.parts_value > 0 ? `${Math.round((d.profit / d.parts_value) * 100)}%` : "none";
    const p = primary(d);
    const v = profitView(d, p.profit, p.kind);
    const url = safeUrl(d.listing_url);
    const lf = flipOf(d);
    const reasons = matchReasons(d);
    const figures = p.kind === "flip"
      ? `<div><dt>Cost</dt><dd title="Price ${money(d.price)} + shipping ${money(d.shipping)} + tax ${money(d.tax)}">${money(allIn(d))}</dd></div>
         <div><dt>PC sale</dt><dd>${money(lf.est_local_sale)}</dd></div>
         <div><dt>Max buy</dt><dd>${money(maxItemOf(lf))}</dd></div>`
      : `<div><dt>Cost</dt><dd title="Price ${money(d.price)} + shipping ${money(d.shipping)} + tax ${money(d.tax)}">${money(allIn(d))}</dd></div>
         <div><dt>Est. resale</dt><dd>${money(d.parts_value)}</dd></div>
         <div><dt>ROI</dt><dd>${roiText(d, "parts")}</dd></div>`;

    wrap.innerHTML = `
      <article class="deal receipt ${cardClasses(d)}${near ? " is-near" : ""}" id="deal-${d._key}" data-key="${d._key}">
        <a class="deal-media" href="${url}" target="_blank" rel="noopener" tabindex="-1" aria-hidden="true">
          ${media(d, 500, "placeholder")}
          <span class="media-tag">${esc(d.search)}</span>
          ${reasons ? `<span class="media-tag is-match">${d.completes_build ? "Completes build" : "Shelf match"}</span>` : ""}
        </a>
        <div class="deal-body">
          <p class="r-meta">${meta}</p>
          <h2><a href="${url}" target="_blank" rel="noopener" title="${esc(d.title)}">${esc(d.title)}</a></h2>
          <div class="deal-profit">
            <div>
              <span class="profit-label">${STRATEGY[p.kind]} · est. net</span>
              <strong class="profit-value ${v.cls}">${v.text}</strong>
            </div>
            ${confidence(d)}
          </div>
          ${altStrategy(d, p.kind)}
          <dl class="deal-figures">${figures}</dl>
          <div class="deal-folds">
            <details class="breakdown">
              <summary>Breakdown</summary>
              <ul class="lines">
                ${parts}
                ${line("Parts value", money(d.parts_value), "sub")}
                ${line("Price", cost(d.price), "", "price")}
                ${line("Shipping", cost(d.shipping), "", "shipping")}
                ${line("Sales tax", cost(d.tax), "", "tax")}
                ${line("Profit", money(d.profit), "total", "profit")}
                ${line("Margin", margin, "margin")}
              </ul>
            </details>
            ${flipPlan(d)}
            ${flags}
          </div>
          <div class="card-actions">
            <button type="button" class="open-desk" data-key="${d._key}">Review deal</button>
            ${triageButtons(d)}
          </div>
        </div>
      </article>`;
    return wrap;
  }

  function createRow(d) {
    const p = primary(d);
    const v = profitView(d, p.profit, p.kind);
    const url = safeUrl(d.listing_url);
    const lf = flipOf(d);
    const meta = [d.search, d.condition, d.post_date, d.best_offer ? "Best Offer" : ""].filter(Boolean).map(esc).join(" · ");
    const notes = d.flags.length ? ` · ${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}` : "";
    const match = matchReasons(d) ? `<span class="row-tag">${d.completes_build ? "Completes build" : "Shelf match"}</span>` : "";
    const other = lf ? (p.kind === "flip" ? "parts" : "flip") : null;
    const otherAmount = other === "flip" ? lf.local_profit : d.profit;
    const ov = other ? profitView(d, otherAmount, other) : null;
    return `
      <tr class="deal-row ${cardClasses(d)}" id="deal-${d._key}" data-key="${d._key}">
        <td class="thumb"><span class="thumb-box">${media(d, 140, "ph")}</span></td>
        <td class="t">
          <a href="${url}" target="_blank" rel="noopener" title="${esc(d.title)}">${esc(d.title)}</a>
          <p class="r-meta" title="${esc(d.flags.join("\n"))}">${meta}${esc(notes)} ${match}</p>
        </td>
        <td>${money(allIn(d))}</td>
        <td>${money(p.kind === "flip" ? lf.est_local_sale : d.parts_value)}</td>
        <td class="p ${v.cls}">${v.text}${strategy === "flip" && p.kind === "parts" ? `<small>parts</small>` : ""}</td>
        <td class="alt">${ov ? `<span class="${ov.cls}">${ov.text}</span><small>${other === "flip" ? "flip" : "parts"}</small>` : '<span class="muted">—</span>'}</td>
        <td>${roiText(d, p.kind)}</td>
        <td>${confidence(d)}</td>
        <td class="acts"><div>
          <button type="button" class="open-desk" data-key="${d._key}">Review deal</button>
          ${triageButtons(d)}
        </div></td>
      </tr>`;
  }

  function tableHtml(rows) {
    const otherName = strategy === "flip" ? "Resell parts" : "Build & flip";
    return `<table class="deal-table">
      <thead><tr><th><span class="visually-hidden">Photo</span></th><th>Listing</th><th>Cost</th><th>${strategy === "flip" ? "Sale" : "Est. resale"}</th><th>${STRATEGY[strategy]}</th><th>${otherName}</th><th>ROI</th><th>Confidence</th><th><span class="visually-hidden">Actions</span></th></tr></thead>
      <tbody>${rows.map(createRow).join("")}</tbody></table>`;
  }

  function listingKeyId(d) {
    return String(d.item_id || d.listing_url || d.title || "");
  }

  function isListingHidden(d) {
    const iid = listingKeyId(d);
    if (!iid) return false;
    if (triageState.bought && triageState.bought[iid]) return true;
    const dis = triageState.dismissed && triageState.dismissed[iid];
    if (!dis) return false;
    const prevPrice = Number(dis.price || 0);
    if (prevPrice > 0 && Number(d.price || 0) < prevPrice - 0.01) return false;
    return true;
  }

  // ------------------------------------------------------------------
  // Summary: one line of scan facts and one row of metrics
  // ------------------------------------------------------------------
  function ago(date) {
    const mins = Math.round((Date.now() - date.getTime()) / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return `${mins} minute${mins === 1 ? "" : "s"} ago`;
    const hours = Math.round(mins / 60);
    if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
    return "on " + date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  }

  function drawMeta() {
    $("scan-meta").innerHTML =
      `<span class="num">${listings.length.toLocaleString()}</span> listings analyzed <span class="sep">·</span> Updated ${ago(scannedAt)}`;
  }
  setInterval(drawMeta, 30000);

  function drawHero(deals) {
    const target = targetFor(strategy);
    const n = deals.length;
    const spend = deals.reduce((s, d) => s + allIn(d), 0);
    drawMeta();

    $("kpi-scanned").textContent = pool.length.toLocaleString();
    $("kpi-scanned-note").textContent = `of ${listings.length.toLocaleString()} scanned, after filters`;

    $("kpi-clearing-label").textContent = `Clear $${target} ${strategy === "flip" ? "flipping" : "profit"}`;
    const clearing = $("kpi-clearing");
    clearing.textContent = n.toLocaleString();
    clearing.classList.toggle("is-muted", n === 0);
    const nHigh = deals.filter(d => d.confidence !== "low").length;
    $("kpi-clearing-note").textContent = n ? `${nHigh} with high confidence` : "None yet. Closest are under near misses";

    // The headline profit only counts estimates backed by solid comps, under the chosen strategy.
    const scored = pool.filter(d => primary(d).kind === strategy);
    const confident = scored.filter(d => d.confidence !== "low");
    const bestSure = confident.length ? Math.max(...confident.map(d => primary(d).profit)) : null;
    const bestAny = scored.length ? Math.max(...scored.map(d => primary(d).profit)) : null;
    $("kpi-top-label").textContent = strategy === "flip" ? "Best confident flip" : "Best confident profit";
    const top = $("kpi-top");
    top.textContent = bestSure === null ? "—" : signed(bestSure);
    top.classList.toggle("is-profit", bestSure !== null && bestSure >= target);
    const topNote = $("kpi-top-note");
    const speculative = bestAny !== null && (bestSure === null || bestAny > bestSure);
    topNote.textContent = speculative ? `${signed(bestAny)} possible, low-confidence estimate` : bestSure === null ? "No high-confidence listings in view" : "Highest among high-confidence listings";
    topNote.classList.toggle("is-risk", speculative);

    $("kpi-spend").textContent = money(spend);
    $("kpi-spend").classList.toggle("is-muted", n === 0);
  }

  function drawCoverage(data) {
    const reports = data.coverage || [];
    const rows = reports.map(r => {
      const window = r.age_hours === 720 ? "Past 30 days" : `Past ${r.age_hours || 4} hours`;
      const scope = r.name === "Combo" ? `${r.pages || 0} page${r.pages === 1 ? "" : "s"}` : "Newest page";
      const notes = [
        r.excluded_ddr3 ? `${r.excluded_ddr3} DDR3 excluded` : "",
        r.details_failed ? `${r.details_failed} without details` : "",
        r.invalid_listings ? `${r.invalid_listings} invalid listings skipped` : "",
        r.date_unknown ? `${r.date_unknown} dates unverified` : "",
      ].filter(Boolean).join(", ");
      return `<tr>
        <td>${esc(r.name)}</td><td>${window}</td><td>${scope}</td>
        <td>${(r.fetched || 0).toLocaleString()}</td><td>${(r.analyzed || 0).toLocaleString()}</td><td>${(r.reused || 0).toLocaleString()}</td>
        <td class="note">${esc(notes) || "—"}</td>
        <td class="${r.complete ? "ok" : "partial"}">${r.complete ? "search complete" : "partial coverage"}</td>
      </tr>`;
    }).join("");
    $("coverage").innerHTML = reports.length
      ? `<table><thead><tr><th>Search</th><th>Window</th><th>Scope</th><th>Fetched</th><th>Analyzed</th><th>Cached</th><th class="note">Notes</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>`
      : "No coverage report for this scan.";

    // Surface coverage only when it changes how to read the results: a paginated search
    // that stopped early, or listings scored without their descriptions.
    const problems = [];
    reports.forEach(r => {
      if (r.name === "Combo" && !r.complete) problems.push(`${r.name} stopped before covering its full window`);
      if (r.details_failed) problems.push(`${r.details_failed} ${r.name} listing${r.details_failed === 1 ? "" : "s"} scored without descriptions`);
    });
    const warning = $("coverage-warning");
    warning.hidden = !problems.length;
    warning.innerHTML = problems.length
      ? `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg><span>${esc(problems.join(". "))}. Some profits may be missing or overstated.</span>`
      : "";
  }

  $("scan-details-toggle").addEventListener("click", e => {
    const panel = $("scan-details");
    panel.hidden = !panel.hidden;
    e.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
    e.currentTarget.textContent = panel.hidden ? "View scan details" : "Hide scan details";
  });

  // ------------------------------------------------------------------
  // Chart: what a listing costs (x) against what its parts sell for (y)
  // ------------------------------------------------------------------
  function niceStep(raw) {
    const p = 10 ** Math.floor(Math.log10(raw));
    const n = raw / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
  }

  function drawChart(shownKeys) {
    const W = chart.clientWidth || 640;
    const H = chart.clientHeight || 300;
    const m = { l: 56, r: 12, t: 28, b: 40 };
    const top = Math.max(50, ...pool.map(d => Math.max(allIn(d), d.parts_value)));
    const step = niceStep(top / 4);
    const D = Math.ceil((top * 1.08) / step) * step;
    const x = v => m.l + (v / D) * (W - m.l - m.r);
    const y = v => H - m.b - (v / D) * (H - m.t - m.b);
    const dm = targetFor("parts");

    let grid = "";
    for (let v = 0; v <= D + 0.001; v += step / 4) {
      const major = Math.abs(v / step - Math.round(v / step)) < 0.001;
      grid += `<line class="${major ? "major" : "minor"}" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`;
      grid += `<line class="${major ? "major" : "minor"}" y1="${m.t}" y2="${H - m.b}" x1="${x(v)}" x2="${x(v)}"/>`;
      if (major) {
        grid += `<text class="tick" x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">$${v}</text>`;
        grid += `<text class="tick" x="${x(v)}" y="${H - m.b + 18}" text-anchor="middle">$${v}</text>`;
      }
    }

    const angle = (Math.atan2(y(D) - y(0), x(D) - x(0)) * 180) / Math.PI;
    const lv = D * 0.8;
    const mv = Math.max(0, Math.min(D * 0.55, D - dm - step * 0.2));
    const zone = dm < D
      ? `<polygon class="zone" points="${x(0)},${y(Math.max(0, dm))} ${x(D - Math.max(0, dm))},${y(D)} ${x(0)},${y(D)}"/>`
      : "";
    const minLine = dm < D
      ? `<line class="min-line" x1="${x(0)}" y1="${y(dm)}" x2="${x(D - dm)}" y2="${y(D)}"/>
         <text class="line-label min-label" transform="translate(${x(mv)},${y(mv + dm) - 8}) rotate(${angle})">+$${dm} profit</text>`
      : "";

    // Deals last so they sit on top.
    const pts = pool.slice().sort((a, b) => isPartsDeal(a) - isPartsDeal(b)).map(d => {
      const cls = ["pt", isPartsDeal(d) ? "deal" : "", d.confidence === "low" ? "low" : "", shownKeys.has(d._key) ? "" : "filtered"].join(" ");
      return `<g class="${cls}" data-key="${d._key}" transform="translate(${x(allIn(d))},${y(d.parts_value)})" tabindex="0" role="button"
                aria-label="${esc(d.title)}, profit ${money(d.profit)}">
                <circle class="hit" r="12"/><circle class="mark" r="5"/></g>`;
    }).join("");

    chart.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">
        <g class="grid">${grid}</g>
        ${zone}
        <line class="even" x1="${x(0)}" y1="${y(0)}" x2="${x(D)}" y2="${y(D)}"/>
        <text class="line-label" transform="translate(${x(lv)},${y(lv) + 16}) rotate(${angle})">break-even</text>
        ${minLine}
        <text class="axis-label" x="${W - m.r}" y="${H - 4}" text-anchor="end">Cost with shipping and tax</text>
        <text class="axis-label" x="${m.l - 8}" y="12" text-anchor="end">Parts value</text>
        <g class="pts">${pts}</g>
      </svg>`;
  }

  function byKey(key) {
    return listings.find(d => String(d._key) === String(key));
  }

  function showTip(g) {
    const d = byKey(g.dataset.key);
    if (!d) return;
    const hidden = g.classList.contains("filtered");
    tip.innerHTML = `
      <div class="tip-title">${esc(d.title)}</div>
      <div class="tip-figures">${signed(d.profit)} profit · ${money(allIn(d))} cost · ${money(d.parts_value)} resale${d.confidence === "low" ? " · low confidence" : ""}</div>
      ${hidden ? `<div class="tip-note">Not in the list below</div>` : ""}`;
    tip.hidden = false;
    const wrap = chart.getBoundingClientRect();
    const r = g.getBoundingClientRect();
    const cx = r.left + r.width / 2 - wrap.left;
    const cy = r.top - wrap.top;
    const left = Math.min(Math.max(0, cx - tip.offsetWidth / 2), wrap.width - tip.offsetWidth);
    tip.style.left = left + "px";
    tip.style.top = Math.max(0, cy - tip.offsetHeight - 8) + "px";
    linkCard(d._key, true);
  }

  function hideTip(g) {
    tip.hidden = true;
    if (g) linkCard(g.dataset.key, false);
  }

  function linkCard(key, on) {
    const card = $("deal-" + key);
    if (card) card.classList.toggle("linked", on);
  }

  function jumpTo(key) {
    const card = $("deal-" + key);
    if (!card) return;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.remove("flash");
    void card.offsetWidth; // restart the animation
    card.classList.add("flash");
  }

  chart.addEventListener("mouseover", e => { const g = e.target.closest(".pt"); if (g) showTip(g); });
  chart.addEventListener("mouseout", e => { const g = e.target.closest(".pt"); if (g && !g.contains(e.relatedTarget)) hideTip(g); });
  chart.addEventListener("focusin", e => { const g = e.target.closest(".pt"); if (g) showTip(g); });
  chart.addEventListener("focusout", e => { const g = e.target.closest(".pt"); if (g) hideTip(g); });
  chart.addEventListener("click", e => { const g = e.target.closest(".pt"); if (g) jumpTo(g.dataset.key); });
  chart.addEventListener("keydown", e => {
    const g = e.target.closest(".pt");
    if (g && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); jumpTo(g.dataset.key); }
  });

  // Hovering a card lifts its dot in the chart. Both result lists share the handlers.
  [container, nearContainer].forEach(list => {
    list.addEventListener("mouseover", e => {
      const card = e.target.closest("[data-key].deal, [data-key].deal-row");
      chart.querySelectorAll(".pt.on").forEach(p => p.classList.remove("on"));
      if (card) chart.querySelector(`.pt[data-key="${card.dataset.key}"]`)?.classList.add("on");
    });
    list.addEventListener("mouseleave", () => chart.querySelectorAll(".pt.on").forEach(p => p.classList.remove("on")));
    list.addEventListener("click", onListClick);
  });

  async function onListClick(e) {
    if (e.target.closest("[data-clear-filters]")) { resetFilters(); return; }
    const button = e.target.closest(".open-desk");
    if (button) {
      try {
        sessionStorage.setItem("pc-deal-desk-import", JSON.stringify(byKey(button.dataset.key)));
        location.href = "/";
      } catch (error) { alert("Browser storage is blocked. Open the deal desk and paste the listing text instead."); }
      return;
    }
    const dismissBtn = e.target.closest(".dismiss-btn");
    if (dismissBtn) {
      const d = byKey(dismissBtn.dataset.key);
      if (!d) return;
      const action = isListingHidden(d) ? "restore" : "dismiss";
      const res = await fetch("/api/triage", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, item_id: listingKeyId(d), price: d.price, title: d.title }),
      });
      if (res.ok) {
        triageState = await res.json();
        render();
      }
      return;
    }
    const boughtBtn = e.target.closest(".bought-btn");
    if (boughtBtn) {
      const d = byKey(boughtBtn.dataset.key);
      if (!d) return;
      const defaultPaid = allIn(d).toFixed(2);
      const entered = window.prompt(`Actual landed cost paid (USD) for "${d.title.slice(0, 60)}":`, defaultPaid);
      if (entered === null) return;
      const landedCost = Number(entered);
      if (!Number.isFinite(landedCost) || landedCost < 0) {
        summary.textContent = "· Enter a valid cost of 0 or more.";
        return;
      }
      boughtBtn.disabled = true;
      const res = await fetch("/api/triage/bought", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item_id: listingKeyId(d),
          title: d.title,
          price: d.price,
          landed_cost: landedCost,
          parts: d.parts || [],
          extras: d.extras || [],
        }),
      });
      if (res.ok) {
        const out = await res.json();
        triageState = out.triage;
        summary.textContent = `· Moved ${(out.added_inventory_ids || []).length} part(s) from "${d.title.slice(0, 48)}" into Inventory (${money(landedCost)}).`;
        render();
      } else {
        boughtBtn.disabled = false;
      }
    }
  }

  // ------------------------------------------------------------------
  // Filters: search text, search chips, the Filters menu and presets
  // ------------------------------------------------------------------
  const chipInputs = () => [...searchFilters.querySelectorAll("input")];
  const checkedSearches = () => chipInputs().filter(i => i.checked).map(i => i.value);

  function chipHtml(s) {
    return `<label class="chip"><input type="checkbox" value="${esc(s)}" checked><span>${esc(s)}</span><span class="chip-count" data-count-for="${esc(s)}"></span></label>`;
  }
  function drawSearchChips(searches) {
    searchFilters.innerHTML = `<button type="button" class="chip chip-all" aria-pressed="true">All</button>` + searches.map(chipHtml).join("");
    allSearchesWereOn = true;
  }
  function addSearchChip(s) {
    if (!s || chipInputs().some(i => i.value === s)) return;
    searchFilters.insertAdjacentHTML("beforeend", chipHtml(s));
  }
  function syncAllChip() {
    const inputs = chipInputs();
    allSearchesWereOn = inputs.every(i => i.checked);
    const all = searchFilters.querySelector(".chip-all");
    if (all) all.setAttribute("aria-pressed", String(allSearchesWereOn));
  }

  // With "All" on, picking a chip narrows to that search. Clearing the last chip returns to All.
  searchFilters.addEventListener("change", e => {
    const input = e.target;
    if (allSearchesWereOn) chipInputs().forEach(i => { i.checked = i === input; });
    if (!chipInputs().some(i => i.checked)) chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    refilter();
  });
  searchFilters.addEventListener("click", e => {
    if (!e.target.closest(".chip-all")) return;
    chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    refilter();
  });

  function matchesQuery(d, q) {
    if (!q) return true;
    const hay = [d.title, d.search, d.condition, ...(d.parts || []).map(p => `${p.model} ${p.name}`), ...(d.extras || []).map(x => x.model || x.name || "")]
      .join(" ").toLowerCase();
    return q.split(/\s+/).every(word => hay.includes(word));
  }

  function filterState() {
    return {
      toggles: Object.fromEntries(Object.keys(TOGGLE_DEFAULTS).map(id => [id, !!toggle(id)])),
      target: parseFloat(minProfitSelect.value),
      sort: sortSelect.value,
      strategy,
    };
  }

  function activeFilterCount() {
    const s = filterState();
    const changed = Object.keys(TOGGLE_DEFAULTS).filter(id => s.toggles[id] !== TOGGLE_DEFAULTS[id]).length;
    return changed + (s.target !== defaultTarget(strategy) ? 1 : 0);
  }

  function drawFilterChrome() {
    const n = activeFilterCount();
    $("filters-count").textContent = n ? String(n) : "";
    const narrowed = n > 0 || searchBox.value.trim() !== "" || !chipInputs().every(i => i.checked) || sortSelect.value !== "profit";
    $("clear-filters").hidden = !narrowed;
    drawPresets();
  }

  function resetFilters() {
    Object.entries(TOGGLE_DEFAULTS).forEach(([id, on]) => { if ($(id)) $(id).checked = on; });
    targets[strategy] = null;
    drawTargetOptions();
    sortSelect.value = "profit";
    searchBox.value = "";
    chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    refilter();
  }

  // Presets: three built in, plus any the user saves in this browser.
  const BUILTIN_PRESETS = [
    { name: "Confident deals", state: { toggles: { ...TOGGLE_DEFAULTS, hide_low: true, show_near: false }, sort: "profit", strategy: "parts" } },
    { name: "PC flips", state: { toggles: { ...TOGGLE_DEFAULTS, flip_only: true }, sort: "profit", strategy: "flip" } },
    { name: "Shelf matches", state: { toggles: { ...TOGGLE_DEFAULTS, shelf_only: true }, sort: "inventory_match" } },
  ];
  function userPresets() {
    try { const list = JSON.parse(store.get("scanner-presets") || "[]"); return Array.isArray(list) ? list : []; } catch { return []; }
  }
  function presetMatches(state) {
    const now = filterState();
    return Object.keys(TOGGLE_DEFAULTS).every(id => !!(state.toggles || {})[id] === now.toggles[id])
      && (!state.sort || state.sort === now.sort)
      && (!state.strategy || state.strategy === now.strategy)
      && (state.target == null || state.target === now.target);
  }
  function drawPresets() {
    const all = [...BUILTIN_PRESETS.map(p => ({ ...p, builtin: true })), ...userPresets()];
    $("presets").innerHTML = all.map((p, i) => `
      <span class="preset${presetMatches(p.state) ? " is-active" : ""}">
        <button type="button" data-preset="${i}">${esc(p.name)}</button>
        ${p.builtin ? "" : `<button type="button" class="preset-del" data-del-preset="${i - BUILTIN_PRESETS.length}" aria-label="Delete preset ${esc(p.name)}">×</button>`}
      </span>`).join("");
  }
  function applyPreset(state) {
    Object.keys(TOGGLE_DEFAULTS).forEach(id => { if ($(id)) $(id).checked = !!(state.toggles || {})[id]; });
    if (state.strategy && state.strategy !== strategy) setStrategy(state.strategy, false);
    if (state.target != null) {
      if (![...minProfitSelect.options].some(o => parseFloat(o.value) === state.target)) minProfitSelect.add(new Option("$" + state.target, String(state.target)));
      minProfitSelect.value = String(state.target);
    }
    if (state.sort) sortSelect.value = state.sort;
    refilter();
  }
  $("presets").addEventListener("click", e => {
    const del = e.target.closest("[data-del-preset]");
    if (del) {
      const list = userPresets();
      list.splice(Number(del.dataset.delPreset), 1);
      store.set("scanner-presets", JSON.stringify(list));
      drawPresets();
      return;
    }
    const pick = e.target.closest("[data-preset]");
    if (!pick) return;
    const all = [...BUILTIN_PRESETS, ...userPresets()];
    const preset = all[Number(pick.dataset.preset)];
    if (preset) applyPreset(preset.state);
  });
  $("save-preset").addEventListener("click", () => {
    const name = (window.prompt("Name these filters", "My filters") || "").trim().slice(0, 40);
    if (!name) return;
    const list = userPresets().filter(p => p.name !== name);
    list.push({ name, state: filterState() });
    store.set("scanner-presets", JSON.stringify(list.slice(-8)));
    drawPresets();
  });
  $("reset-filters").addEventListener("click", resetFilters);
  $("clear-filters").addEventListener("click", resetFilters);

  // The Filters menu: a popover that closes on Escape or a click outside it.
  function setMenu(open) {
    filtersPanel.hidden = !open;
    filtersToggle.setAttribute("aria-expanded", String(open));
    if (open) filtersPanel.querySelector("select, input")?.focus();
  }
  filtersToggle.addEventListener("click", () => setMenu(filtersPanel.hidden));
  document.addEventListener("click", e => {
    if (!filtersPanel.hidden && !e.target.closest(".menu")) setMenu(false);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !filtersPanel.hidden) { setMenu(false); filtersToggle.focus(); }
  });

  // ------------------------------------------------------------------
  function sortList(list) {
    const sort = sortSelect.value;
    if (sort === "profit") list.sort((a, b) => primary(b).profit - primary(a).profit);
    if (sort === "inventory_match") {
      list.sort((a, b) => {
        const am = (a.completes_build ? 2 : (matchReasons(a) ? 1 : 0));
        const bm = (b.completes_build ? 2 : (matchReasons(b) ? 1 : 0));
        if (bm !== am) return bm - am;
        return (b.shelf_local_profit ?? primary(b).profit) - (a.shelf_local_profit ?? primary(a).profit);
      });
    }
    if (sort === "newest") list.sort((a, b) => new Date(b.created) - new Date(a.created));
    if (sort === "price_asc") list.sort((a, b) => a.price - b.price);
    return list;
  }

  // Filters that apply before the search chips, so each chip can show its own count.
  function passesFilters(d, q) {
    return !(toggle("min_spec_only") && d.meets_min_spec === false)
      && !(toggle("hide_hc_loss") && d.confidence !== "low" && d.profit <= maxHighConfLoss && !(flipOf(d) && strategy === "flip" && flipOf(d).local_profit > 0))
      && !(toggle("hide_low") && d.confidence === "low")
      && !(toggle("flip_only") && d.flip_ready === false)
      && !(toggle("shelf_only") && !matchReasons(d))
      && (toggle("show_dismissed") ? true : !isListingHidden(d))
      && matchesQuery(d, q);
  }

  function fill(list, rows, near) {
    list.innerHTML = "";
    list.classList.toggle("is-table", view === "table" && rows.length > 0);
    if (view === "table") { list.innerHTML = tableHtml(rows); return; }
    rows.forEach((d, i) => {
      const card = createCard(d, near);
      if (firstRender && !near && i < 10) { card.classList.add("rise"); card.style.setProperty("--i", i + 1); }
      list.appendChild(card);
    });
  }

  function refilter() {
    nearLimit = NEAR_PAGE;
    render();
  }

  function render() {
    const q = searchBox.value.trim().toLowerCase();
    const checked = checkedSearches();
    const passing = listings.filter(d => passesFilters(d, q));
    pool = passing.filter(d => checked.includes(d.search));

    // Per-search counts on the chips, after every other filter.
    searchFilters.querySelectorAll("[data-count-for]").forEach(el => {
      const n = passing.filter(d => d.search === el.dataset.countFor).length;
      el.textContent = n.toLocaleString();
    });

    const sorted = sortList(pool.slice());
    const deals = sorted.filter(isDeal);
    const nearAll = toggle("show_near") ? sorted.filter(d => !isDeal(d)) : [];
    const near = nearAll.slice(0, nearLimit);
    const target = targetFor(strategy);
    const way = strategy === "flip" ? "building and flipping" : "reselling parts";

    $("legend-min").textContent = "$" + targetFor("parts");
    drawHero(deals);
    drawChart(new Set([...deals, ...near].map(d => d._key)));
    drawFilterChrome();

    $("deals-title").textContent = deals.length ? "Deals" : "No deals clear your target";
    const sortName = sortSelect.options[sortSelect.selectedIndex].text.toLowerCase();
    dealsCount.innerHTML = deals.length
      ? `<strong>${deals.length.toLocaleString()}</strong> ${deals.length === 1 ? "listing clears" : "listings clear"} $${target} ${way} · ${esc(sortName)}`
      : `${pool.length.toLocaleString()} listings checked against $${target} ${way}`;

    if (!pool.length) {
      container.classList.remove("is-table");
      container.innerHTML = empty("search", "No listings match these filters",
        "Clear the search, include more categories or relax the filters.",
        `<button type="button" class="btn" data-clear-filters>Clear filters</button>`);
    } else if (!deals.length) {
      container.classList.remove("is-table");
      container.innerHTML = `<div class="inline-empty">
        <span class="empty-art">${icon("search")}</span>
        <div><strong>Nothing clears $${target} right now</strong>
        <span>${nearAll.length ? `The ${nearAll.length === 1 ? "closest listing is" : `${Math.min(nearAll.length, nearLimit)} closest listings are`} below as near misses. They are not buys at their asking price.` : "Lower the target in Filters, or check back after the next scan."}</span></div>
      </div>`;
    } else {
      fill(container, deals, false);
    }

    const nearHead = $("near-head");
    nearHead.hidden = !nearAll.length;
    nearContainer.hidden = !nearAll.length;
    $("near-count").textContent = nearAll.length
      ? `${nearAll.length.toLocaleString()} under the $${target} target. Shown for comparison, not as buys.`
      : "";
    if (nearAll.length) fill(nearContainer, near, true); else nearContainer.innerHTML = "";
    const more = nearAll.length - near.length;
    $("near-more-row").hidden = more <= 0;
    $("near-more").textContent = more > 0 ? `Show ${Math.min(more, NEAR_PAGE)} more of ${more.toLocaleString()}` : "";

    firstRender = false;
  }

  $("near-more").addEventListener("click", () => { nearLimit += NEAR_PAGE; render(); });

  function setView(next) {
    view = next;
    store.set("scanner-view", view);
    document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    if (listings.length) render();
  }
  document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.addEventListener("click", () => setView(b.dataset.view)));
  setView(view);

  document.querySelectorAll("[data-strategy]").forEach(b => b.addEventListener("click", () => setStrategy(b.dataset.strategy)));
  document.querySelectorAll("[data-strategy]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.strategy === strategy)));

  // "v" flips between grid and table.
  document.addEventListener("keydown", e => {
    if (e.key !== "v" || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable) return;
    setView(view === "grid" ? "table" : "grid");
  });

  // Skeleton cards while the first scan loads.
  loadingScreen.querySelector(".skeleton-grid").innerHTML = Array.from({ length: 10 }, () => `
    <div class="sk-card"><div class="skeleton sk-media"></div><div class="sk-body">
      <span class="skeleton sk-line" style="width:38%"></span>
      <span class="skeleton sk-line" style="width:94%"></span>
      <span class="skeleton sk-line" style="width:68%"></span>
      <span class="skeleton" style="height:26px;width:46%;margin-top:10px"></span>
      <span class="skeleton sk-line" style="width:100%;margin-top:10px"></span>
    </div></div>`).join("");

  let filtersInitialized = false;

  function drawUsage(usage) {
    const el = $("api-usage");
    if (!el || !usage) return;
    el.innerHTML = `<span class="sep" aria-hidden="true">·</span> API calls today <span class="num">${Number(usage.calls || 0).toLocaleString()}</span> of ${Number(usage.daily_limit || 4500).toLocaleString()}`;
  }

  function applyScanData(data) {
    scannedAt = new Date(data.scanned_at * 1000);
    listings = data.listings.map((d, i) => ({ ...d, _key: i }));
    configMin = data.min_profit;
    if (typeof data.min_local_flip_profit === "number") configFlipMin = data.min_local_flip_profit;
    if (typeof data.max_high_conf_loss === "number") maxHighConfLoss = data.max_high_conf_loss;
    if (!filtersInitialized) {
      drawTargetOptions();
      drawSearchChips(data.searches);
      filtersInitialized = true;
    } else {
      (data.searches || []).forEach(addSearchChip);
    }
    drawUsage(data.api_usage);
    errorsBox.innerHTML = data.errors.map(e => `<p class="error">${esc(e)}</p>`).join("");
    drawCoverage(data);
    loadingScreen.hidden = true;
    hero.hidden = false;
    overview.hidden = false;
    resultsHead.hidden = false;
    container.hidden = false;
    render();
  }

  let refreshing = false;
  async function refreshInBackground(force = false) {
    if (refreshing) return;
    refreshing = true;
    const btn = $("refresh");
    btn.disabled = true;
    summary.textContent = "· Checking for new listings…";
    try {
      const res = await fetch(force ? "/api/deals?refresh=1" : "/api/deals");
      const fresh = await res.json();
      applyScanData(fresh);
      summary.textContent = "";
    } catch (err) {
      console.error("Background refresh failed:", err);
      summary.textContent = "· Refresh failed";
    } finally {
      btn.disabled = false;
      refreshing = false;
    }
  }

  try {
    try {
      const triRes = await fetch("/api/triage");
      if (triRes.ok) triageState = await triRes.json();
    } catch { /* ignore triage load error */ }
    const forceRefresh = location.search.includes("refresh=1");
    // Load cached listings immediately when available so navigating to Scanner is instant.
    const response = await fetch(forceRefresh ? "/api/deals?refresh=1" : "/api/deals?cached=1");
    const data = await response.json();
    applyScanData(data);
    if (forceRefresh) {
      history.replaceState(null, "", location.pathname);
    } else if (data.cached && data.stale) {
      refreshInBackground(true);
    }
  } catch (err) {
    console.error("Error loading deals:", err);
    loadingScreen.removeAttribute("aria-busy");
    loadingScreen.innerHTML = empty("search", "Couldn't load deals", "Check the terminal running app.py.");
  }

  Object.keys(TOGGLE_DEFAULTS).forEach(id => { if ($(id)) $(id).addEventListener("change", refilter); });
  [minProfitSelect, sortSelect].forEach(el => el.addEventListener("change", refilter));
  let searchTimer;
  searchBox.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(refilter, 120); });
  $("refresh").addEventListener("click", () => { refreshInBackground(true); });

  if ($("fast-scan")) {
    $("fast-scan").addEventListener("click", async () => {
      const btn = $("fast-scan");
      btn.disabled = true;
      summary.textContent = "· Scanning listings from the past 2 hours…";
      try {
        const res = await fetch("/api/fast-scan");
        const out = await res.json();
        drawUsage(out.api_usage);
        const incoming = out.listings || [];
        if (incoming.length) {
          const byId = new Map();
          for (const d of incoming) byId.set(listingKeyId(d), d);
          for (const d of listings) {
            const k = listingKeyId(d);
            if (!byId.has(k)) byId.set(k, d);
          }
          listings = [...byId.values()].map((d, i) => ({ ...d, _key: i }));
          incoming.forEach(d => addSearchChip(d.search));
          scannedAt = new Date((out.scanned_at || Date.now() / 1000) * 1000);
          render();
          summary.textContent = `· Fast scan merged ${incoming.length} listing(s) from the past 2 hours.`;
        } else {
          summary.textContent = "· Fast scan finished: no new listings in the past 2 hours.";
        }
      } catch {
        summary.textContent = "· Fast scan failed.";
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("send-alerts")) {
    $("send-alerts").addEventListener("click", async () => {
      const btn = $("send-alerts");
      btn.disabled = true;
      try {
        const res = await fetch("/api/alerts/check", { method: "POST" });
        const out = await res.json();
        const via = (out.channels || []).join(" + ") || "configured channel";
        summary.textContent = out.configured
          ? `· Alerts (${via}): sent ${out.sent} of ${out.candidates} new flip-ready candidate(s).`
          : `· Found ${out.candidates} alert candidate(s). Set ALERT_EMAIL_USER and ALERT_EMAIL_APP_PASSWORD in .env to email alerts.`;
      } catch {
        summary.textContent = "· Alert check failed.";
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("load-auctions")) {
    $("load-auctions").addEventListener("click", async () => {
      const btn = $("load-auctions");
      btn.disabled = true;
      summary.textContent = "· Checking ending-soon auctions…";
      try {
        const res = await fetch("/api/auctions");
        const out = await res.json();
        const auc = (out.listings || []).map((d, i) => ({ ...d, _key: listings.length + i }));
        if (auc.length) {
          listings = [...auc, ...listings];
          auc.forEach(d => addSearchChip(d.search));
          render();
          summary.textContent = `· Loaded ${auc.length} ending-soon auction(s) (next ${out.window_minutes || 90} min).`;
        } else {
          summary.textContent = "· No ending-soon watchlist auctions right now.";
        }
      } catch {
        summary.textContent = "· Could not load ending-soon auctions.";
      } finally {
        btn.disabled = false;
      }
    });
  }

  // Redraw the chart at the new width.
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!listings.length) return;
      const shownKeys = new Set([...document.querySelectorAll(".deal[data-key], .deal-row[data-key]")].map(c => Number(c.dataset.key)));
      drawChart(shownKeys);
    }, 120);
  });
});
