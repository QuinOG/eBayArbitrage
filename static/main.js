document.addEventListener("DOMContentLoaded", async function () {
  const $ = id => document.getElementById(id);
  const { esc, money, safeUrl, icon, empty, imageUrl } = window.Parts;
  const loadingScreen = $("loading");
  const hero = $("hero");
  const overview = $("overview");
  const chart = $("chart");
  const tip = $("chart-tip");
  const container = $("deals-container");
  const dealsCount = $("deals-count");
  const resultsHead = $("results-head");
  const summary = $("summary");
  const errorsBox = $("errors");
  const searchFilters = $("search-filters");
  const hideLow = $("hide_low");
  const flipOnly = $("flip_only");
  const showDismissed = $("show_dismissed");
  const minProfitSelect = $("min_profit");
  const sortSelect = $("sort_by");

  let listings = [];
  let triageState = { dismissed: {}, bought: {} };
  let configMin = 20;
  let pool = [];          // listings in the chart: checked searches, after "hide low confidence"
  let scannedAt = new Date();
  let firstRender = true;
  let view = "grid";
  try { if (localStorage.getItem("scanner-view") === "table") view = "table"; } catch { /* storage blocked */ }

  // A cost line: "-$60.00", or "$0.00" when there is nothing to subtract.
  const cost = n => (n ? money(-n) : money(0));
  const allIn = d => d.price + d.shipping + d.tax;

  // The profit cutoff picked in the dropdown. "all" shows losses too.
  function minimumProfit() {
    return minProfitSelect.value === "all" ? -Infinity : parseFloat(minProfitSelect.value);
  }

  // What counts as a deal. With "all" selected, the config minimum still decides.
  function dealMin() {
    return minProfitSelect.value === "all" ? configMin : parseFloat(minProfitSelect.value);
  }

  const isDeal = d => d.profit >= dealMin();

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

  const signed = n => (n > 0 ? "+" : "") + money(n);
  const roi = d => (allIn(d) > 0 ? `${Math.round((d.profit / allIn(d)) * 100)}%` : "—");

  // Profit tone: a confident gain is the only emerald number. A thin-comp estimate drops to
  // secondary text with an approximate sign, so a large guess never outshouts a solid deal.
  function profitView(d) {
    const low = d.confidence === "low";
    if (d.profit < 0) return { cls: "is-loss", text: money(d.profit) };
    if (low) return { cls: "is-speculative", text: "≈ " + signed(d.profit) };
    return { cls: isDeal(d) ? "is-gain" : "is-flat", text: signed(d.profit) };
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

  function createCard(d) {
    const wrap = document.createElement("div");
    wrap.className = "receipt-wrap";
    const low = d.confidence === "low";
    const parts = d.parts.length
      ? d.parts.map(partLine).join("")
      : `<li class="part"><span class="l-name unknown">No parts identified</span></li>`;
    // Notes stay folded so cards are quick to scan. A low-confidence deal opens them.
    const flags = d.flags.length
      ? `<details class="notes"${low && isDeal(d) ? " open" : ""}>
           <summary>${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}</summary>
           <ul class="flags">${d.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul>
         </details>`
      : "";
    const meta = [d.condition, d.post_date].filter(Boolean).map(esc).join(" · ");
    const margin = d.parts_value > 0 ? `${Math.round((d.profit / d.parts_value) * 100)}%` : "none";
    const p = profitView(d);
    const url = safeUrl(d.listing_url);
    const lf = d.local_flip && d.local_flip.applicable ? d.local_flip : null;
    const invReasons = Array.isArray(d.inventory_reasons) && d.inventory_reasons.length ? d.inventory_reasons : null;
    const invHtml = invReasons
      ? `<p class="r-meta" style="color:var(--good,#10b981);font-weight:600;margin:4px 0 0;">${d.completes_build ? "Completes build: " : "Inventory match: "}${esc(invReasons.join(" · "))}</p>`
      : "";
    const flipHtml = lf
      ? `<p class="r-meta" style="margin:6px 0 0;">Local PC flip (${esc(lf.target_platform || "PC")} + ${esc(lf.target_gpu || "GPU")}): <strong class="${lf.local_profit >= 120 ? "good" : ""}">${signed(lf.local_profit)}</strong> (Sale ${money(lf.est_local_sale)} · Max BIN ${money(lf.max_buy_price)} · Offer ${money(lf.max_offer_price)})</p>`
      : "";

    wrap.innerHTML = `
      <article class="deal receipt ${cardClasses(d)}" id="deal-${d._key}" data-key="${d._key}">
        <a class="deal-media" href="${url}" target="_blank" rel="noopener" tabindex="-1" aria-hidden="true">
          ${media(d, 500, "placeholder")}
          <span class="media-tag">${esc(d.search)}</span>
        </a>
        <div class="deal-body">
          <p class="r-meta">${meta}</p>
          <h2><a href="${url}" target="_blank" rel="noopener">${esc(d.title)}</a></h2>
          ${invHtml}
          ${flipHtml}
          <div class="deal-profit">
            <div>
              <span class="profit-label">Est. net profit</span>
              <strong class="profit-value ${p.cls}">${p.text}</strong>
            </div>
            ${confidence(d)}
          </div>
          <dl class="deal-figures">
            <div><dt>Cost</dt><dd title="Price ${money(d.price)} + shipping ${money(d.shipping)} + tax ${money(d.tax)}">${money(allIn(d))}</dd></div>
            <div><dt>Est. resale</dt><dd>${money(d.parts_value)}</dd></div>
            <div><dt>ROI</dt><dd>${roi(d)}</dd></div>
          </dl>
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
            ${flags}
          </div>
          <div class="card-actions">
            <button type="button" class="open-desk" data-key="${d._key}">Review in deal desk</button>
            ${triageButtons(d)}
          </div>
        </div>
      </article>`;
    return wrap;
  }

  function createRow(d) {
    const p = profitView(d);
    const url = safeUrl(d.listing_url);
    const meta = [d.search, d.condition, d.post_date].filter(Boolean).map(esc).join(" · ");
    const notes = d.flags.length ? ` · ${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}` : "";
    return `
      <tr class="deal-row ${cardClasses(d)}" id="deal-${d._key}" data-key="${d._key}">
        <td class="thumb"><span class="thumb-box">${media(d, 140, "ph")}</span></td>
        <td class="t">
          <a href="${url}" target="_blank" rel="noopener" title="${esc(d.title)}">${esc(d.title)}</a>
          <p class="r-meta" title="${esc(d.flags.join("\n"))}">${meta}${esc(notes)}</p>
        </td>
        <td>${money(allIn(d))}</td>
        <td>${money(d.parts_value)}</td>
        <td class="p ${p.cls}">${p.text}</td>
        <td>${roi(d)}</td>
        <td>${confidence(d)}</td>
        <td class="acts"><div>
          <button type="button" class="open-desk" data-key="${d._key}">Review</button>
          ${triageButtons(d)}
        </div></td>
      </tr>`;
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

  function drawHero() {
    const dm = dealMin();
    const deals = pool.filter(isDeal);
    const confident = pool.filter(d => d.confidence !== "low");
    const n = deals.length;
    const spend = deals.reduce((s, d) => s + allIn(d), 0);
    drawMeta();

    $("kpi-scanned").textContent = pool.length.toLocaleString();
    $("kpi-scanned-note").textContent = `of ${listings.length.toLocaleString()} scanned, after filters`;

    $("kpi-clearing-label").textContent = `Clear $${dm} profit`;
    $("kpi-clearing").textContent = n.toLocaleString();
    const nHigh = deals.filter(d => d.confidence !== "low").length;
    $("kpi-clearing-note").textContent = n ? `${nHigh} with high confidence` : "Lower the minimum or add searches";

    // The headline profit only counts estimates backed by solid comps.
    const bestSure = confident.length ? Math.max(...confident.map(d => d.profit)) : null;
    const bestAny = pool.length ? Math.max(...pool.map(d => d.profit)) : null;
    const top = $("kpi-top");
    top.textContent = bestSure === null ? "—" : signed(bestSure);
    top.classList.toggle("is-profit", bestSure !== null && bestSure >= dm);
    const topNote = $("kpi-top-note");
    const speculative = bestAny !== null && (bestSure === null || bestAny > bestSure);
    topNote.textContent = speculative ? `${signed(bestAny)} possible, low-confidence estimate` : bestSure === null ? "No high-confidence listings in view" : "Highest among high-confidence listings";
    topNote.classList.toggle("is-risk", speculative);

    $("kpi-spend").textContent = money(spend);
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
  // Chart: what a listing costs (x) against what its parts sell for (y), on graph paper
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
    const dm = dealMin();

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
    const pts = pool.slice().sort((a, b) => isDeal(a) - isDeal(b)).map(d => {
      const cls = ["pt", isDeal(d) ? "deal" : "", d.confidence === "low" ? "low" : "", shownKeys.has(d._key) ? "" : "filtered"].join(" ");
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
      ${hidden ? `<div class="tip-note">Below the minimum, not in the list</div>` : ""}`;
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

  // Hovering a receipt lifts its dot in the chart.
  container.addEventListener("mouseover", e => {
    const card = e.target.closest("[data-key].deal, [data-key].deal-row");
    chart.querySelectorAll(".pt.on").forEach(p => p.classList.remove("on"));
    if (card) chart.querySelector(`.pt[data-key="${card.dataset.key}"]`)?.classList.add("on");
  });
  container.addEventListener("mouseleave", () => chart.querySelectorAll(".pt.on").forEach(p => p.classList.remove("on")));
  container.addEventListener("click", async e => {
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
      boughtBtn.disabled = true;
      const res = await fetch("/api/triage/bought", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item_id: listingKeyId(d),
          title: d.title,
          price: d.price,
          landed_cost: allIn(d),
          parts: d.parts || [],
        }),
      });
      if (res.ok) {
        const out = await res.json();
        triageState = out.triage;
        summary.textContent = `· Moved ${(out.added_inventory_ids || []).length} part(s) from "${d.title.slice(0, 48)}" into Inventory.`;
        render();
      } else {
        boughtBtn.disabled = false;
      }
    }
  });

  // ------------------------------------------------------------------
  function render() {
    const min = minimumProfit();
    const checked = Array.from(searchFilters.querySelectorAll("input:checked")).map(cb => cb.value);
    pool = listings.filter(d =>
      checked.includes(d.search)
      && !(hideLow.checked && d.confidence === "low")
      && !(flipOnly && flipOnly.checked && d.flip_ready === false)
      && (showDismissed && showDismissed.checked ? true : !isListingHidden(d))
    );
    let shown = pool.filter(d => d.profit >= min);

    const sort = sortSelect.value;
    if (sort === "profit") shown.sort((a, b) => b.profit - a.profit);
    if (sort === "local_profit") shown.sort((a, b) => (b.local_profit || -9999) - (a.local_profit || -9999));
    if (sort === "inventory_match") {
      shown.sort((a, b) => {
        const am = (a.completes_build ? 2 : (a.inventory_reasons && a.inventory_reasons.length ? 1 : 0));
        const bm = (b.completes_build ? 2 : (b.inventory_reasons && b.inventory_reasons.length ? 1 : 0));
        if (bm !== am) return bm - am;
        return (b.local_profit || b.profit) - (a.local_profit || a.profit);
      });
    }
    if (sort === "newest") shown.sort((a, b) => new Date(b.created) - new Date(a.created));
    if (sort === "price_asc") shown.sort((a, b) => a.price - b.price);

    $("legend-min").textContent = "$" + dealMin();
    drawHero();
    drawChart(new Set(shown.map(d => d._key)));

    container.innerHTML = "";
    container.classList.toggle("is-table", view === "table");
    if (!shown.length) {
      container.innerHTML = empty("search", "No listings match these filters",
        "Lower the minimum profit, include more searches or show low-confidence listings.");
    } else if (view === "table") {
      container.innerHTML = `<table class="deal-table">
        <thead><tr><th><span class="visually-hidden">Photo</span></th><th>Listing</th><th>Cost</th><th>Est. resale</th><th>Net profit</th><th>ROI</th><th>Confidence</th><th></th></tr></thead>
        <tbody>${shown.map(createRow).join("")}</tbody></table>`;
    } else {
      shown.forEach((d, i) => {
        const card = createCard(d);
        if (firstRender && i < 8) { card.classList.add("rise"); card.style.setProperty("--i", i + 1); }
        container.appendChild(card);
      });
    }
    const sortName = sortSelect.options[sortSelect.selectedIndex].text.toLowerCase();
    dealsCount.innerHTML = `<strong>${shown.length.toLocaleString()} ${shown.length === 1 ? "listing" : "listings"}</strong> of ${pool.length.toLocaleString()} in view, sorted by ${esc(sortName)}`;

    firstRender = false;
  }

  function setView(next) {
    view = next;
    try { localStorage.setItem("scanner-view", view); } catch { /* storage blocked */ }
    document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    if (listings.length) render();
  }
  document.querySelectorAll(".view-toggle [data-view]").forEach(b => b.addEventListener("click", () => setView(b.dataset.view)));
  setView(view);

  let filtersInitialized = false;

  function applyScanData(data) {
    scannedAt = new Date(data.scanned_at * 1000);
    listings = data.listings.map((d, i) => ({ ...d, _key: i }));
    configMin = data.min_profit;
    const configValue = String(data.min_profit);
    if (![...minProfitSelect.options].some(o => o.value === configValue)) {
      minProfitSelect.add(new Option("$" + configValue, configValue), 0);
    }
    if (!filtersInitialized) {
      minProfitSelect.value = "all";
      searchFilters.innerHTML = data.searches
        .map(s => `<label><input type="checkbox" value="${esc(s)}" checked>${esc(s)}</label>`)
        .join("");
      filtersInitialized = true;
    }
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
    loadingScreen.innerHTML = empty("search", "Couldn't load deals", "Check the terminal running app.py.");
  }

  [hideLow, flipOnly, showDismissed, minProfitSelect, sortSelect].filter(Boolean).forEach(el => el.addEventListener("change", render));
  searchFilters.addEventListener("change", render);
  $("refresh").addEventListener("click", () => { refreshInBackground(true); });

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
          const existingSearches = new Set([...searchFilters.querySelectorAll("input")].map(i => i.value));
          for (const d of auc) {
            if (!existingSearches.has(d.search)) {
              existingSearches.add(d.search);
              searchFilters.insertAdjacentHTML("beforeend", `<label><input type="checkbox" value="${esc(d.search)}" checked>${esc(d.search)}</label>`);
            }
          }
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
      const shownKeys = new Set([...container.querySelectorAll("[id^='deal-'][data-key]")].map(c => Number(c.dataset.key)));
      drawChart(shownKeys);
    }, 120);
  });
});
