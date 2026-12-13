document.addEventListener("DOMContentLoaded", async function () {
  const $ = id => document.getElementById(id);
  const { esc, money, safeUrl, icon, empty, imageUrl } = window.Parts;
  const DV = window.DealView;
  const loadingScreen = $("loading");
  const hero = $("hero");
  const container = $("deals-container");
  const auctionsContainer = $("auctions-container");
  const dealsCount = $("deals-count");
  const resultsHead = $("results-head");
  const summary = $("summary");
  const errorsBox = $("errors");
  const searchFilters = $("search-filters");
  const searchBox = $("deal-search");
  const minDiscountSelect = $("min_discount");
  const sortSelect = $("sort_by");
  const filtersToggle = $("filters-toggle");
  const filtersPanel = $("filters-panel");

  // On/off filters in the Filters menu, with their defaults.
  const TOGGLE_DEFAULTS = { shelf_only: false, show_dismissed: false };
  const toggle = id => $(id) && $(id).checked;
  const DEFAULT_SORT = "match";

  let listings = [];      // eligible deals from the server
  let auctions = [];      // specialist view, never mixed into deals
  let triageState = { dismissed: {}, bought: {} };
  let ruleMin = 10;       // the server's minimum discount; the filter can only raise it
  let feed = { state: "not_scanned", message: "" };
  let diagnostics = null;
  let monitoring = null;
  let pricing = null;
  let pool = [];
  let scannedAt = new Date();
  let firstRender = true;
  let allSearchesWereOn = true;

  const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* storage blocked */ } },
  };
  let view = store.get("scanner-view") === "table" ? "table" : "grid";

  const decisionOf = d => d.deal_decision || null;
  const deliveredCents = d => (decisionOf(d) || {}).delivered_cents;
  const discountOf = d => DV.discountPct(decisionOf(d)) ?? 0;
  const isLive = d => DV.isLive(decisionOf(d));
  const matchReasons = d => (Array.isArray(d.inventory_reasons) && d.inventory_reasons.length ? d.inventory_reasons : null);
  const matchRank = d => (d.completes_build ? 2 : matchReasons(d) ? 1 : 0);
  const minDiscount = () => Math.max(ruleMin, parseFloat(minDiscountSelect.value) || ruleMin);

  // ------------------------------------------------------------------
  // Listing cards and table rows
  // ------------------------------------------------------------------
  function line(label, value, cls = "") {
    return `<li class="${cls}"><span class="l-name">${label}</span><span class="l-dots"></span><span class="l-val">${value}</span></li>`;
  }

  function media(d, size, cls) {
    const src = imageUrl(d.image_url, size);
    return src
      ? `<img src="${src}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">`
      : `<span class="${cls}">${icon(d.search)}</span>`;
  }

  function matchTag(d) {
    if (!matchReasons(d)) return "";
    return d.completes_build ? "Completes build" : "Fits your shelf";
  }

  function triageButtons(d) {
    const hidden = isListingHidden(d);
    return `
      <button type="button" class="card-triage-btn bought-btn btn-icon" data-key="${d._key}" aria-label="Bought" title="Bought: move it into Inventory">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>
      </button>
      <button type="button" class="card-triage-btn dismiss-btn btn-icon" data-key="${d._key}" aria-label="${hidden ? "Restore" : "Dismiss"}" title="${hidden ? "Restore" : "Dismiss"}">
        ${hidden
          ? `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>`
          : `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>`}
      </button>`;
  }

  function costFold(dec) {
    const c = dec.cost || {};
    const assumptions = Array.isArray(c.assumptions) && c.assumptions.length
      ? `<p class="fold-label">Assumptions</p><ul class="plain-list">${c.assumptions.map(a => `<li><span>${esc(a)}</span></li>`).join("")}</ul>` : "";
    const m = dec.market || {};
    const range = typeof m.q1_cents === "number" && typeof m.q3_cents === "number"
      ? `${DV.centsMoney(m.q1_cents)} to ${DV.centsMoney(m.q3_cents)}` : "—";
    const age = typeof m.age_days === "number" ? `${m.age_days} day${m.age_days === 1 ? "" : "s"} ago` : "—";
    return `<details class="breakdown"><summary>Cost and market</summary>
      <ul class="lines">
        ${line("Price", DV.centsMoney(c.price_cents))}
        ${line("Shipping", DV.centsMoney(c.shipping_cents))}
        ${line("Estimated tax", DV.centsMoney(c.tax_cents))}
        ${line("Delivered", DV.centsMoney(dec.delivered_cents), "total")}
        ${line("Used sold median", DV.centsMoney(dec.market_cents), "sub")}
        ${line("Comparable sales", String(dec.sample_count ?? "—"))}
        ${line("Middle half", range)}
        ${line("Newest sale", age)}
        ${line(`Limit at ${Math.round(dec.min_discount_pct ?? ruleMin)}% off`, DV.centsMoney(dec.max_delivered_cents), "margin")}
      </ul>${assumptions}</details>`;
  }

  function evidenceFold(dec) {
    const ev = DV.evidence(dec);
    const quotes = ev.quotes.map(q => `<li><span>“${esc(q.text)}”${q.source ? `<small>${esc(q.source)}</small>` : ""}</span></li>`).join("");
    return `<details class="breakdown"><summary>Condition: ${esc(ev.label)}</summary>
      ${quotes ? `<ul class="plain-list">${quotes}</ul>` : `<p class="fold-label">No quoted claim.</p>`}
      <p class="fold-label">This is the seller's claim, not a test. Bench test it on arrival.</p></details>`;
  }

  function fitFold(d) {
    const reasons = matchReasons(d);
    if (!reasons) return "";
    const checks = Array.isArray(d.fit_checks) ? d.fit_checks : [];
    const checkRows = checks.map(c => {
      const status = String(c.status || "").replace(/_/g, " ");
      return `<li><span>${esc(c.check || c.name || "Check")}${c.reason ? `<small>${esc(c.reason)}</small>` : ""}</span><span>${esc(status)}</span></li>`;
    }).join("");
    return `<details class="breakdown flip-plan"><summary>${d.completes_build ? "Completes a verified build" : "Fits your shelf"}</summary>
      <ul class="plain-list">${reasons.map(r => `<li><span>${esc(r)}</span></li>`).join("")}</ul>
      ${checkRows ? `<p class="fold-label">Fit checks</p><ul class="plain-list">${checkRows}</ul>` : ""}
      ${d.completes_build ? "" : `<p class="fold-label">Not every fit check is confirmed, so this does not claim to finish a build.</p>`}
    </details>`;
  }

  function createCard(d) {
    const wrap = document.createElement("div");
    wrap.className = "receipt-wrap";
    const dec = decisionOf(d);
    const url = safeUrl(d.listing_url);
    const meta = [d.condition, d.post_date, d.best_offer ? "Best Offer" : ""].filter(Boolean).map(esc).join(" · ");
    const flags = (d.flags || []).length
      ? `<details class="notes"><summary>${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}</summary>
           <ul class="flags">${d.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul></details>`
      : "";
    const tag = matchTag(d);
    wrap.innerHTML = `
      <article class="deal receipt deal-card" id="deal-${d._key}" data-key="${d._key}">
        <a class="deal-media" href="${url}" target="_blank" rel="noopener" tabindex="-1" aria-hidden="true">
          ${media(d, 500, "placeholder")}
          <span class="media-tag">${esc(d.search)}</span>
          ${tag ? `<span class="media-tag is-match">${tag}</span>` : ""}
        </a>
        <div class="deal-body">
          <p class="r-meta">${meta}</p>
          <h2><a href="${url}" target="_blank" rel="noopener" title="${esc(d.title)}">${esc(d.title)}</a></h2>
          <div class="deal-profit">
            <div>
              <span class="profit-label">Delivered cost against used market</span>
              <strong class="profit-value is-gain">${esc(DV.discountText(dec))}${DV.qualifiedCheckHtml(dec)}</strong>
            </div>
            <span class="confidence" title="${esc(DV.untilText(dec))}">${esc(DV.untilText(dec))}</span>
          </div>
          <dl class="deal-figures">
            <div><dt>Delivered</dt><dd>${DV.centsMoney(dec.delivered_cents)}</dd></div>
            <div><dt>Used market</dt><dd title="${dec.sample_count ?? 0} comparable sales">${DV.centsMoney(dec.market_cents)}</dd></div>
            <div><dt>Sales</dt><dd>${esc(String(dec.sample_count ?? "—"))}</dd></div>
          </dl>
          <div class="deal-folds">
            ${costFold(dec)}
            ${evidenceFold(dec)}
            ${fitFold(d)}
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
    const dec = decisionOf(d);
    const url = safeUrl(d.listing_url);
    const meta = [d.search, d.condition, d.post_date].filter(Boolean).map(esc).join(" · ");
    const tag = matchTag(d);
    return `
      <tr class="deal-row deal-card" id="deal-${d._key}" data-key="${d._key}">
        <td class="thumb"><span class="thumb-box">${media(d, 140, "ph")}</span></td>
        <td class="t">
          <a href="${url}" target="_blank" rel="noopener" title="${esc(d.title)}">${esc(d.title)}</a>
          <p class="r-meta">${meta} ${tag ? `<span class="row-tag">${tag}</span>` : ""}</p>
        </td>
        <td>${DV.centsMoney(dec.delivered_cents)}</td>
        <td>${DV.centsMoney(dec.market_cents)}<small>${esc(String(dec.sample_count ?? 0))} sold</small></td>
        <td class="p is-gain">${esc(DV.discountText(dec))}${DV.qualifiedCheckHtml(dec)}</td>
        <td>${esc(DV.evidence(dec).label)}</td>
        <td>${esc(DV.untilText(dec))}</td>
        <td class="acts"><div>
          <button type="button" class="open-desk" data-key="${d._key}">Review deal</button>
          ${triageButtons(d)}
        </div></td>
      </tr>`;
  }

  function tableHtml(rows) {
    return `<table class="deal-table">
      <thead><tr><th><span class="visually-hidden">Photo</span></th><th>Listing</th><th>Delivered</th><th>Used market</th><th>Discount</th><th>Condition</th><th>Expires</th><th><span class="visually-hidden">Actions</span></th></tr></thead>
      <tbody>${rows.map(createRow).join("")}</tbody></table>`;
  }

  // Auctions are a separate specialist list. They show the current bid, never a deal verdict.
  function auctionCard(d) {
    const url = safeUrl(d.listing_url);
    const ends = d.end_date ? new Date(d.end_date) : null;
    const left = ends && !isNaN(ends) ? Math.max(0, Math.round((ends - Date.now()) / 60000)) : null;
    return `<div class="receipt-wrap"><article class="deal receipt no-deal-card" data-key="${d._key}">
      <a class="deal-media" href="${url}" target="_blank" rel="noopener" tabindex="-1" aria-hidden="true">
        ${media(d, 500, "placeholder")}<span class="media-tag">Auction</span></a>
      <div class="deal-body">
        <p class="r-meta">${esc([d.search, d.condition, left !== null ? `ends in ${left} min` : ""].filter(Boolean).join(" · "))}</p>
        <h2><a href="${url}" target="_blank" rel="noopener">${esc(d.title)}</a></h2>
        <dl class="deal-figures">
          <div><dt>Current bid</dt><dd>${money(d.price || 0)}</dd></div>
          <div><dt>Bids</dt><dd>${esc(String(d.bid_count ?? 0))}</dd></div>
          <div><dt>Shipping</dt><dd>${d.shipping_unknown ? "Unknown" : money(d.shipping || 0)}</dd></div>
        </dl>
        <div class="card-actions"><button type="button" class="open-desk" data-auction="${d._key}">Review in deal desk</button></div>
      </div></article></div>`;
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
  // Summary, monitoring and diagnostics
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
    const scanned = diagnostics ? diagnostics.scanned : 0;
    $("scan-meta").innerHTML =
      `<span class="num">${scanned.toLocaleString()}</span> listings checked <span class="sep">·</span> Updated ${ago(scannedAt)}`;
  }

  const MONITOR_LABEL = { ok: "Running", degraded: "Degraded", stale: "Stopped", never_ran: "Not started", unknown: "Unknown" };

  function ageText(seconds) {
    if (typeof seconds !== "number") return "";
    if (seconds < 90) return `${Math.round(seconds)} s ago`;
    if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
    return `${Math.round(seconds / 3600)} h ago`;
  }

  function drawMonitoring() {
    const m = monitoring || { status: "unknown" };
    const status = MONITOR_LABEL[m.status] ? m.status : "unknown";
    const value = $("kpi-monitor");
    value.textContent = MONITOR_LABEL[status];
    value.classList.toggle("is-profit", status === "ok");
    value.classList.toggle("is-loss", status === "stale");
    value.classList.toggle("is-muted", status === "unknown" || status === "never_ran");
    const note = $("kpi-monitor-note");
    note.textContent = m.heartbeat_age_s != null ? `Heartbeat ${ageText(m.heartbeat_age_s)}`
      : status === "never_ran" ? "Run python deal_worker.py" : (m.message || "No heartbeat");
    note.classList.toggle("is-risk", status !== "ok");

    const issues = [...(Array.isArray(m.issues) ? m.issues : [])];
    if (m.partial_coverage && m.coverage_message) issues.push(m.coverage_message);
    if (status === "stale") issues.unshift("Monitoring stopped. New deals are not being watched or sent.");
    if (status === "never_ran") issues.unshift("The monitoring worker has never run. Start it with python deal_worker.py.");
    if (pricing && pricing.models && !pricing.credible) issues.push("No model has enough dated sold prices to qualify a deal.");
    const warn = $("monitor-warning");
    warn.hidden = !issues.length;
    warn.innerHTML = issues.length
      ? `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg><span>${esc([...new Set(issues)].join(" "))}</span>`
      : "";

    const fail = m.last_delivery_failure;
    const rows = [
      ["Status", MONITOR_LABEL[status]],
      ["Last heartbeat", m.heartbeat_at || "never"],
      ["Last complete scan", m.last_success_at || "never"],
      ["Oldest unprocessed result", m.oldest_unprocessed_at || "none"],
      ["Channels", (m.channels || []).join(", ") || "none"],
      ["Last delivery failure", fail ? `${fail.at} · ${fail.channel} · ${fail.error}` : "none"],
    ];
    if (pricing) {
      rows.push(["Models with usable sold prices", `${pricing.credible || 0} of ${pricing.models || 0}`]);
      if (pricing.oldest_credible_age_days != null) rows.push(["Oldest usable price data", `${pricing.oldest_credible_age_days} days`]);
    }
    $("monitor-details").innerHTML = `<table><thead><tr><th>Monitoring and pricing</th><th class="note"></th></tr></thead><tbody>${
      rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td class="note">${esc(v)}</td></tr>`).join("")}</tbody></table>`;
  }

  function drawDiagnostics() {
    const d = diagnostics;
    if (!d) { $("decision-diagnostics").innerHTML = ""; return; }
    const reasons = Object.entries(d.by_reason || {});
    const counts = [
      ["Deals", d.eligible], ["Rejected", d.rejected], ["Rejected for missing price data", d.no_price_data],
      ["Expired, waiting for recheck", d.expired], ["Not yet checked", d.undecided], ["Auctions, not considered", d.auctions],
    ];
    $("decision-diagnostics").innerHTML = `<table><thead><tr><th>Deal checks</th><th>Listings</th></tr></thead><tbody>
      ${counts.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${Number(v || 0).toLocaleString()}</td></tr>`).join("")}
      ${reasons.map(([code, n]) => `<tr><td class="note">${esc(DV.reasonText(code))}</td><td>${Number(n).toLocaleString()}</td></tr>`).join("")}
    </tbody></table>`;
  }

  function drawHero(deals) {
    drawMeta();
    const n = deals.length;
    const kDeals = $("kpi-deals");
    kDeals.textContent = n.toLocaleString();
    kDeals.classList.toggle("is-muted", n === 0);
    const matched = deals.filter(d => matchReasons(d)).length;
    $("kpi-deals-note").textContent = n ? `${matched} fit your shelf` : "None qualify right now";

    const best = n ? deals.reduce((a, b) => (discountOf(b) > discountOf(a) ? b : a)) : null;
    const kBest = $("kpi-best");
    kBest.textContent = best ? `${Math.floor(discountOf(best))}%` : "—";
    kBest.classList.toggle("is-profit", !!best);
    $("kpi-best-note").textContent = best ? `${DV.centsMoney(deliveredCents(best))} against ${DV.centsMoney(decisionOf(best).market_cents)}` : `Rule: ${ruleMin}% below market`;

    const spend = deals.reduce((s, d) => s + (deliveredCents(d) || 0), 0);
    $("kpi-spend").textContent = DV.centsMoney(spend);
    $("kpi-spend").classList.toggle("is-muted", n === 0);
    drawMonitoring();
  }
  setInterval(() => { if (diagnostics) { drawMeta(); render(); } }, 30000);

  function drawCoverage(data) {
    const reports = data.coverage || [];
    const rows = reports.map(r => {
      const window = r.age_hours === 720 ? "Past 30 days" : `Past ${r.age_hours || 4} hours`;
      const scope = Number.isInteger(r.pages) ? `${r.pages} page${r.pages === 1 ? "" : "s"}` : "Unknown";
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

    const problems = [];
    reports.forEach(r => {
      if (!r.complete) problems.push(`${r.name} stopped before covering its full window`);
      if (r.details_failed) problems.push(`${r.details_failed} ${r.name} listing${r.details_failed === 1 ? "" : "s"} could not be checked for condition`);
    });
    const warning = $("coverage-warning");
    warning.hidden = !problems.length;
    warning.innerHTML = problems.length
      ? `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg><span>${esc(problems.join(". "))}. Some deals may be missing.</span>`
      : "";
  }

  $("scan-details-toggle").addEventListener("click", e => {
    const panel = $("scan-details");
    panel.hidden = !panel.hidden;
    e.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
    e.currentTarget.textContent = panel.hidden ? "View scan details" : "Hide scan details";
  });

  // ------------------------------------------------------------------
  // Clicks: review, dismiss, bought
  // ------------------------------------------------------------------
  const byKey = key => listings.find(d => String(d._key) === String(key));

  function openInDesk(d) {
    try {
      sessionStorage.setItem("pc-deal-desk-import", JSON.stringify(d));
      location.href = "/";
    } catch (error) { alert("Browser storage is blocked. Open the deal desk and paste the listing text instead."); }
  }

  auctionsContainer.addEventListener("click", e => {
    const button = e.target.closest("[data-auction]");
    if (!button) return;
    const d = auctions.find(a => String(a._key) === button.dataset.auction);
    if (d) openInDesk(d);
  });

  container.addEventListener("click", async e => {
    if (e.target.closest("[data-clear-filters]")) { resetFilters(); return; }
    if (e.target.closest("[data-refresh]")) { refreshInBackground(true); return; }
    const button = e.target.closest(".open-desk");
    if (button) { const d = byKey(button.dataset.key); if (d) openInDesk(d); return; }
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
      if (res.ok) { triageState = await res.json(); render(); }
      return;
    }
    const boughtBtn = e.target.closest(".bought-btn");
    if (boughtBtn) {
      const d = byKey(boughtBtn.dataset.key);
      if (!d) return;
      const cents = deliveredCents(d);
      const defaultPaid = typeof cents === "number" ? (cents / 100).toFixed(2) : String(d.price || 0);
      const entered = window.prompt(`Actual delivered cost paid (USD) for "${d.title.slice(0, 60)}":`, defaultPaid);
      if (entered === null) return;
      const landedCost = Number(entered);
      if (!Number.isFinite(landedCost) || landedCost < 0) { summary.textContent = "· Enter a valid cost of 0 or more."; return; }
      boughtBtn.disabled = true;
      const res = await fetch("/api/triage/bought", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_id: listingKeyId(d), title: d.title, price: d.price, landed_cost: landedCost, parts: d.parts || [], extras: d.extras || [] }),
      });
      if (res.ok) {
        const out = await res.json();
        triageState = out.triage;
        summary.textContent = `· Moved "${d.title.slice(0, 48)}" into Inventory at ${money(landedCost)}. Record its bench test there.`;
        render();
      } else {
        boughtBtn.disabled = false;
      }
    }
  });

  // ------------------------------------------------------------------
  // Filters: search text, search chips, the Filters menu and saved filters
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
    allSearchesWereOn = chipInputs().every(i => i.checked);
    const all = searchFilters.querySelector(".chip-all");
    if (all) all.setAttribute("aria-pressed", String(allSearchesWereOn));
  }
  searchFilters.addEventListener("change", e => {
    const input = e.target;
    if (allSearchesWereOn) chipInputs().forEach(i => { i.checked = i === input; });
    if (!chipInputs().some(i => i.checked)) chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    render();
  });
  searchFilters.addEventListener("click", e => {
    if (!e.target.closest(".chip-all")) return;
    chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    render();
  });

  function matchesQuery(d, q) {
    if (!q) return true;
    const hay = [d.title, d.search, d.condition, ...(d.parts || []).map(p => `${p.model} ${p.name}`)].join(" ").toLowerCase();
    return q.split(/\s+/).every(word => hay.includes(word));
  }

  function drawDiscountOptions() {
    const current = parseFloat(minDiscountSelect.value) || ruleMin;
    const values = [...new Set([ruleMin, 15, 20, 25, 30].filter(v => v >= ruleMin))].sort((a, b) => a - b);
    minDiscountSelect.innerHTML = values.map(v => `<option value="${v}">${v}%${v === ruleMin ? " (rule)" : ""}</option>`).join("");
    minDiscountSelect.value = String(values.includes(current) ? current : ruleMin);
  }

  function filterState() {
    return {
      toggles: Object.fromEntries(Object.keys(TOGGLE_DEFAULTS).map(id => [id, !!toggle(id)])),
      discount: minDiscount(),
      sort: sortSelect.value,
    };
  }

  function activeFilterCount() {
    const s = filterState();
    return Object.keys(TOGGLE_DEFAULTS).filter(id => s.toggles[id] !== TOGGLE_DEFAULTS[id]).length + (s.discount > ruleMin ? 1 : 0);
  }

  function drawFilterChrome() {
    const n = activeFilterCount();
    $("filters-count").textContent = n ? String(n) : "";
    const narrowed = n > 0 || searchBox.value.trim() !== "" || !chipInputs().every(i => i.checked) || sortSelect.value !== DEFAULT_SORT;
    $("clear-filters").hidden = !narrowed;
    drawPresets();
  }

  function resetFilters() {
    Object.entries(TOGGLE_DEFAULTS).forEach(([id, on]) => { if ($(id)) $(id).checked = on; });
    minDiscountSelect.value = String(ruleMin);
    sortSelect.value = DEFAULT_SORT;
    searchBox.value = "";
    chipInputs().forEach(i => { i.checked = true; });
    syncAllChip();
    render();
  }

  const BUILTIN_PRESETS = [
    { name: "All deals", state: { toggles: { ...TOGGLE_DEFAULTS }, sort: DEFAULT_SORT, discount: null } },
    { name: "Needed now", state: { toggles: { ...TOGGLE_DEFAULTS, shelf_only: true }, sort: DEFAULT_SORT } },
    { name: "Deep discounts", state: { toggles: { ...TOGGLE_DEFAULTS }, sort: "discount", discount: 20 } },
  ];
  function userPresets() {
    try {
      const list = JSON.parse(store.get("scanner-presets-v2") || "[]");
      return Array.isArray(list) ? list.filter(p => p && p.name && p.state) : [];
    } catch { return []; }
  }
  function presetMatches(state) {
    const now = filterState();
    const wanted = state.discount == null ? ruleMin : Math.max(ruleMin, state.discount);
    return Object.keys(TOGGLE_DEFAULTS).every(id => !!(state.toggles || {})[id] === now.toggles[id])
      && (!state.sort || state.sort === now.sort) && wanted === now.discount;
  }
  function drawPresets() {
    const all = [...BUILTIN_PRESETS.map(p => ({ ...p, builtin: true })), ...userPresets()];
    $("presets").innerHTML = all.map((p, i) => `
      <span class="preset${presetMatches(p.state) ? " is-active" : ""}">
        <button type="button" data-preset="${i}">${esc(p.name)}</button>
        ${p.builtin ? "" : `<button type="button" class="preset-del" data-del-preset="${i - BUILTIN_PRESETS.length}" aria-label="Delete saved filter ${esc(p.name)}">×</button>`}
      </span>`).join("");
  }
  function applyPreset(state) {
    Object.keys(TOGGLE_DEFAULTS).forEach(id => { if ($(id)) $(id).checked = !!(state.toggles || {})[id]; });
    const wanted = state.discount == null ? ruleMin : Math.max(ruleMin, state.discount);
    if (![...minDiscountSelect.options].some(o => parseFloat(o.value) === wanted)) minDiscountSelect.add(new Option(`${wanted}%`, String(wanted)));
    minDiscountSelect.value = String(wanted);
    if (state.sort && [...sortSelect.options].some(o => o.value === state.sort)) sortSelect.value = state.sort;
    render();
  }
  $("presets").addEventListener("click", e => {
    const del = e.target.closest("[data-del-preset]");
    if (del) {
      const list = userPresets();
      list.splice(Number(del.dataset.delPreset), 1);
      store.set("scanner-presets-v2", JSON.stringify(list));
      drawPresets();
      return;
    }
    const pick = e.target.closest("[data-preset]");
    if (!pick) return;
    const preset = [...BUILTIN_PRESETS, ...userPresets()][Number(pick.dataset.preset)];
    if (preset) applyPreset(preset.state);
  });
  $("save-preset").addEventListener("click", () => {
    const name = (window.prompt("Name these filters", "My filters") || "").trim().slice(0, 40);
    if (!name) return;
    const list = userPresets().filter(p => p.name !== name);
    list.push({ name, state: filterState() });
    store.set("scanner-presets-v2", JSON.stringify(list.slice(-8)));
    drawPresets();
  });
  $("reset-filters").addEventListener("click", resetFilters);
  $("clear-filters").addEventListener("click", resetFilters);

  function setMenu(open) {
    filtersPanel.hidden = !open;
    filtersToggle.setAttribute("aria-expanded", String(open));
    if (open) filtersPanel.querySelector("select, input")?.focus();
  }
  filtersToggle.addEventListener("click", () => setMenu(filtersPanel.hidden));
  document.addEventListener("click", e => { if (!filtersPanel.hidden && !e.target.closest(".menu")) setMenu(false); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !filtersPanel.hidden) { setMenu(false); filtersToggle.focus(); }
  });

  // ------------------------------------------------------------------
  function sortList(list) {
    const sort = sortSelect.value;
    const byDiscount = (a, b) => discountOf(b) - discountOf(a);
    if (sort === "match") list.sort((a, b) => matchRank(b) - matchRank(a) || byDiscount(a, b));
    if (sort === "discount") list.sort(byDiscount);
    if (sort === "delivered") list.sort((a, b) => (deliveredCents(a) || 0) - (deliveredCents(b) || 0));
    if (sort === "newest") list.sort((a, b) => new Date(b.created) - new Date(a.created));
    return list;
  }

  function passesFilters(d, q) {
    return isLive(d)
      && discountOf(d) >= minDiscount()
      && !(toggle("shelf_only") && !matchReasons(d))
      && (toggle("show_dismissed") ? true : !isListingHidden(d))
      && matchesQuery(d, q);
  }

  function fill(list, rows) {
    list.innerHTML = "";
    list.classList.toggle("is-table", view === "table" && rows.length > 0);
    if (view === "table") { list.innerHTML = tableHtml(rows); return; }
    rows.forEach((d, i) => {
      const card = createCard(d);
      if (firstRender && i < 10) { card.classList.add("rise"); card.style.setProperty("--i", i + 1); }
      list.appendChild(card);
    });
  }

  const EMPTY = {
    not_scanned: ["No scan yet", "Refresh to scan eBay for deals."],
    scan_incomplete: ["Scan incomplete", "Some searches failed or stopped early, so deals may be missing. Refresh to try again."],
    needs_rescan: ["Results need a recheck", "These listings were saved before the deal rule existed. Refresh to check them."],
    no_price_data: ["No usable price data", "Listings were found, but the parts lack enough recent dated sold prices to judge them. Import sold comps for the models you buy."],
    expired: ["Earlier deals expired", "Prices and availability change. Refresh to recheck them."],
    no_qualifying_deals: ["No qualifying deals", "Nothing in the last scan costs enough less than the used market. A quiet feed is a normal result."],
  };

  function render() {
    const q = searchBox.value.trim().toLowerCase();
    const checked = checkedSearches();
    const passing = listings.filter(d => passesFilters(d, q));
    pool = passing.filter(d => checked.includes(d.search));

    searchFilters.querySelectorAll("[data-count-for]").forEach(el => {
      el.textContent = passing.filter(d => d.search === el.dataset.countFor).length.toLocaleString();
    });

    const deals = sortList(pool.slice());
    const live = listings.filter(isLive);
    drawHero(live);
    drawDiagnostics();
    drawFilterChrome();

    $("deals-title").textContent = deals.length ? "Deals" : "No deals";
    const sortName = sortSelect.options[sortSelect.selectedIndex].text.toLowerCase();
    dealsCount.innerHTML = deals.length
      ? `<strong>${deals.length.toLocaleString()}</strong> ${deals.length === 1 ? "part costs" : "parts cost"} at least ${minDiscount()}% less than used market, delivered · ${esc(sortName)}`
      : "";

    container.classList.remove("is-table");
    if (deals.length) {
      fill(container, deals);
    } else if (live.length) {
      container.innerHTML = empty("search", "No deals match these filters",
        `${live.length.toLocaleString()} ${live.length === 1 ? "deal is" : "deals are"} hidden by search, categories or filters.`,
        `<button type="button" class="btn" data-clear-filters>Clear filters</button>`);
    } else {
      // The server state explains an empty feed. An eligible deal that expired in this tab reads as expired.
      const state = listings.length ? "expired" : feed.state;
      const [title, text] = EMPTY[state] || EMPTY.no_qualifying_deals;
      container.innerHTML = `<div class="inline-empty" data-feed-state="${esc(state)}">
        <span class="empty-art">${icon("search")}</span>
        <div><strong>${esc(title)}</strong><span>${esc(text)}</span></div>
        ${state === "no_qualifying_deals" ? "" : `<button type="button" class="btn" data-refresh>Refresh</button>`}
      </div>`;
    }

    $("auctions-head").hidden = !auctions.length;
    auctionsContainer.hidden = !auctions.length;
    auctionsContainer.innerHTML = auctions.map(auctionCard).join("");
    firstRender = false;
  }

  function setView(next) {
    view = next;
    store.set("scanner-view", view);
    document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    if (diagnostics) render();
  }
  document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.addEventListener("click", () => setView(b.dataset.view)));
  setView(view);

  document.addEventListener("keydown", e => {
    if (e.key !== "v" || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable) return;
    setView(view === "grid" ? "table" : "grid");
  });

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
    scannedAt = new Date((data.scanned_at || Date.now() / 1000) * 1000);
    // Keep only fixed-price rows with a live eligible decision, even if an older server sends more.
    listings = (data.listings || []).filter(d => d.deal_decision && d.buying_option !== "AUCTION").map((d, i) => ({ ...d, _key: i }));
    if (typeof data.min_discount_pct === "number") ruleMin = data.min_discount_pct;
    feed = data.feed || feed;
    diagnostics = data.diagnostics || { scanned: listings.length, eligible: listings.length, by_reason: {} };
    monitoring = data.monitoring || null;
    pricing = data.pricing || null;
    if (!filtersInitialized) {
      drawDiscountOptions();
      drawSearchChips(data.searches || []);
      filtersInitialized = true;
    } else {
      drawDiscountOptions();
      (data.searches || []).forEach(addSearchChip);
    }
    listings.forEach(d => addSearchChip(d.search));
    drawUsage(data.api_usage);
    errorsBox.innerHTML = (data.errors || []).map(e => `<p class="error">${esc(e)}</p>`).join("");
    drawCoverage(data);
    loadingScreen.hidden = true;
    hero.hidden = false;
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
      applyScanData(await res.json());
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

  Object.keys(TOGGLE_DEFAULTS).forEach(id => { if ($(id)) $(id).addEventListener("change", render); });
  [minDiscountSelect, sortSelect].forEach(el => el.addEventListener("change", render));
  let searchTimer;
  searchBox.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(render, 120); });
  $("refresh").addEventListener("click", () => { refreshInBackground(true); });

  $("fast-scan").addEventListener("click", async () => {
    const btn = $("fast-scan");
    btn.disabled = true;
    summary.textContent = "· Scanning listings from the past 2 hours…";
    try {
      const out = await (await fetch("/api/fast-scan")).json();
      drawUsage(out.api_usage);
      const incoming = (out.listings || []).filter(d => d.deal_decision);
      const byId = new Map();
      for (const d of incoming) byId.set(listingKeyId(d), d);
      for (const d of listings) if (!byId.has(listingKeyId(d))) byId.set(listingKeyId(d), d);
      listings = [...byId.values()].map((d, i) => ({ ...d, _key: i }));
      incoming.forEach(d => addSearchChip(d.search));
      render();
      const checked = out.diagnostics ? out.diagnostics.scanned : incoming.length;
      summary.textContent = incoming.length
        ? `· Fast scan found ${incoming.length} new deal${incoming.length === 1 ? "" : "s"} among ${checked} listings.`
        : `· Fast scan checked ${checked} listing${checked === 1 ? "" : "s"}. None qualify.`;
    } catch {
      summary.textContent = "· Fast scan failed.";
    } finally {
      btn.disabled = false;
    }
  });

  $("load-auctions").addEventListener("click", async () => {
    const btn = $("load-auctions");
    btn.disabled = true;
    summary.textContent = "· Checking ending-soon auctions…";
    try {
      const out = await (await fetch("/api/auctions")).json();
      auctions = (out.listings || []).map((d, i) => ({ ...d, _key: `a${i}` }));
      render();
      summary.textContent = auctions.length
        ? `· Loaded ${auctions.length} auction${auctions.length === 1 ? "" : "s"} ending in the next ${out.window_minutes || 90} min, listed below the deals.`
        : "· No watchlist auctions are ending soon.";
    } catch {
      summary.textContent = "· Could not load ending-soon auctions.";
    } finally {
      btn.disabled = false;
    }
  });
});
