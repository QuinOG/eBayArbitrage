document.addEventListener("DOMContentLoaded", async function () {
  const $ = id => document.getElementById(id);
  const { esc, money, safeUrl, spread, stamp } = window.Parts;
  const loadingScreen = $("loading");
  const hero = $("hero");
  const overview = $("overview");
  const chart = $("chart");
  const tip = $("chart-tip");
  const container = $("deals-container");
  const dealsCount = $("deals-count");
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
  // Receipts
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

  function createCard(d) {
    const wrap = document.createElement("div");
    wrap.className = "receipt-wrap";
    const low = d.confidence === "low";
    const cls = ["receipt", isDeal(d) ? "deal-card" : "no-deal-card", low ? "low-card" : "", d.profit < 0 ? "loss" : ""].join(" ");
    const parts = d.parts.length
      ? d.parts.map(partLine).join("")
      : `<li class="part"><span class="l-name unknown">No parts identified</span></li>`;
    // Notes stay folded so the receipts are quick to scan. A low-confidence deal opens them.
    const flags = d.flags.length
      ? `<details class="notes"${low && isDeal(d) ? " open" : ""}>
           <summary>${d.flags.length} ${d.flags.length === 1 ? "note" : "notes"}</summary>
           <ul class="flags">${d.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul>
         </details>`
      : "";
    const meta = [d.search, d.condition, d.post_date].filter(Boolean).map(esc).join(" · ");
    const margin = d.parts_value > 0 ? `${Math.round((d.profit / d.parts_value) * 100)}%` : "none";

    wrap.innerHTML = `
      <article class="${cls}" id="deal-${d._key}" data-key="${d._key}">
        <div class="r-head">
          ${stamp(d.profit, dealMin(), d.confidence === "low")}
          <p class="r-meta">${meta}</p>
          <h2><a href="${safeUrl(d.listing_url)}" target="_blank" rel="noopener">${esc(d.title)}</a></h2>
        </div>
        <div class="spread" aria-hidden="true">${spread(d.parts_value, d.price, d.shipping, d.tax, d.profit)}</div>
        <ul class="lines">
          ${parts}
          ${line("Parts value", money(d.parts_value), "sub")}
          ${line("Price", cost(d.price), "", "price")}
          ${line("Shipping", cost(d.shipping), "", "shipping")}
          ${line("Sales tax", cost(d.tax), "", "tax")}
          ${line("Profit", money(d.profit), "total", "profit")}
          ${line("Margin", margin, "margin")}
        </ul>
        ${flags}
        <div class="card-actions">
          <button type="button" class="open-desk" data-key="${d._key}">Review in deal desk</button>
          <div class="card-triage-row">
            <button type="button" class="card-triage-btn bought-btn" data-key="${d._key}" title="Move parts into /inventory">Bought</button>
            <button type="button" class="card-triage-btn dismiss-btn" data-key="${d._key}">${isListingHidden(d) ? "Restore" : "Dismiss"}</button>
          </div>
        </div>
      </article>`;
    return wrap;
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
  // Summary: the scan in one sentence
  // ------------------------------------------------------------------
  function drawHero() {
    const dm = dealMin();
    const deals = pool.filter(isDeal);
    const n = deals.length;
    const profit = deals.reduce((s, d) => s + d.profit, 0);
    const spend = deals.reduce((s, d) => s + allIn(d), 0);

    const time = scannedAt.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).toLowerCase();
    const checked = [...searchFilters.querySelectorAll("input:checked")].map(cb => cb.value);
    summary.textContent = `Scanned at ${time} · ${checked.join(", ") || "no searches selected"}`;

    $("headline").innerHTML =
      `<span class="n">${n}</span> of <span class="n">${pool.length}</span> listings ${n === 1 ? "clears" : "clear"} <span class="n">$${dm}</span> profit`;
    $("hero-sub").innerHTML = n
      ? `Estimated cost <span class="n">${money(spend)}</span> with shipping and tax. Reference spread <span class="n accent">${money(profit)}</span> before resale fees, repairs and pickup. Review a listing in the deal desk before buying.`
      : `Nothing clears your minimum. Lower it or include more searches.`;

    const best = pool.length ? Math.max(...pool.map(d => d.profit)) : null;
    if ($("kpi-scanned")) $("kpi-scanned").textContent = String(pool.length);
    if ($("kpi-clearing")) $("kpi-clearing").textContent = String(n);
    if ($("kpi-top")) $("kpi-top").textContent = best === null ? "—" : money(best);
    if ($("kpi-spend")) $("kpi-spend").textContent = n ? money(spend) : "$0.00";
  }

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
      <div class="tip-figures">${money(d.profit)} profit · ${money(allIn(d))} in · ${money(d.parts_value)} parts</div>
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
    const card = e.target.closest(".receipt");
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
        summary.textContent = `Moved ${(out.added_inventory_ids || []).length} part(s) from "${d.title.slice(0, 48)}" into Inventory.`;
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
    if (sort === "newest") shown.sort((a, b) => new Date(b.created) - new Date(a.created));
    if (sort === "price_asc") shown.sort((a, b) => a.price - b.price);

    $("legend-min").textContent = "$" + dealMin();
    drawHero();
    drawChart(new Set(shown.map(d => d._key)));

    container.innerHTML = "";
    shown.forEach((d, i) => {
      const card = createCard(d);
      if (firstRender && i < 6) { card.classList.add("rise"); card.style.setProperty("--i", i + 1); }
      container.appendChild(card);
    });
    if (!shown.length) {
      container.innerHTML = `<p class="empty">No listings match these filters.</p>`;
    }
    const sortName = sortSelect.options[sortSelect.selectedIndex].text.toLowerCase();
    dealsCount.textContent = `${shown.length} shown of ${listings.length} scanned · by ${sortName}`;

    if (firstRender) hero.classList.add("rise");
    firstRender = false;
  }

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
        .map(s => `<label><input type="checkbox" value="${esc(s)}"${s === "Combo" || !data.searches.includes("Combo") ? " checked" : ""}>${esc(s)}</label>`)
        .join("");
      filtersInitialized = true;
    }
    errorsBox.innerHTML = data.errors.map(e => `<p class="error">${esc(e)}</p>`).join("");
    $("coverage").textContent = (data.coverage || []).map(r => {
      const window = r.age_hours === 720 ? "past 30 days" : `past ${r.age_hours || 4} hours`;
      const scope = r.name === "Combo" ? `${r.pages || 0} pages` : "newest page";
      return `${r.name}, ${window}, ${scope}: ${(r.fetched || 0).toLocaleString()} fetched, ${(r.analyzed || 0).toLocaleString()} analyzed` +
        (r.reused ? `, ${r.reused} cached` : "") +
        (r.excluded_ddr3 ? `, ${r.excluded_ddr3} DDR3 excluded` : "") +
        (r.details_failed ? `, ${r.details_failed} without details` : "") +
        (r.invalid_listings ? `, ${r.invalid_listings} invalid listings skipped` : "") +
        (r.date_unknown ? `, ${r.date_unknown} dates unverified` : "") +
        (r.complete ? ", search complete" : ", partial coverage");
    }).join(". ") + ". Active US fixed-price listings. Parts reference values are estimates, not guaranteed resale proceeds.";
    loadingScreen.hidden = true;
    hero.hidden = false;
    overview.hidden = false;
    dealsCount.hidden = false;
    container.hidden = false;
    render();
  }

  let refreshing = false;
  async function refreshInBackground(force = false) {
    if (refreshing) return;
    refreshing = true;
    const btn = $("refresh");
    btn.disabled = true;
    const prevSummary = summary.textContent;
    summary.textContent = prevSummary ? `${prevSummary} · Checking for new listings...` : "Checking for new listings...";
    try {
      const res = await fetch(force ? "/api/deals?refresh=1" : "/api/deals");
      const fresh = await res.json();
      applyScanData(fresh);
    } catch (err) {
      console.error("Background refresh failed:", err);
      summary.textContent = prevSummary || "Refresh failed";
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
    loadingScreen.innerHTML = '<p class="error">Couldn\'t load deals. Check the terminal running app.py.</p>';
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
          ? `Alerts (${via}): sent ${out.sent} of ${out.candidates} new flip-ready candidate(s).`
          : `Found ${out.candidates} alert candidate(s). Set ALERT_EMAIL_USER and ALERT_EMAIL_APP_PASSWORD in .env to email alerts.`;
      } catch {
        summary.textContent = "Alert check failed.";
      } finally {
        btn.disabled = false;
      }
    });
  }

  if ($("load-auctions")) {
    $("load-auctions").addEventListener("click", async () => {
      const btn = $("load-auctions");
      btn.disabled = true;
      summary.textContent = "Checking ending-soon flip auctions...";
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
          summary.textContent = `Loaded ${auc.length} ending-soon auction(s) (next ${out.window_minutes || 90} min).`;
        } else {
          summary.textContent = "No ending-soon watchlist auctions found right now.";
        }
      } catch {
        summary.textContent = "Could not load ending-soon auctions.";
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
      const shownKeys = new Set([...container.querySelectorAll(".receipt")].map(c => Number(c.dataset.key)));
      drawChart(shownKeys);
    }, 120);
  });
});
