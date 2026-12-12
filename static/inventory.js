(function () {
  const $ = id => document.getElementById(id);
  const { esc, money, safeUrl, icon, empty, imageUrl } = window.Parts;

  const CAT_LABELS = {
    ram: "RAM", cpu: "CPU", mobo: "Motherboard", gpu: "GPU",
    storage: "Storage", psu: "PSU", case: "Case", cooler: "Cooler", other: "Other",
  };
  const STATUS_LABELS = { building: "Building", listed: "Listed locally", sold: "Sold" };
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const signed = n => (n > 0 ? "+" : "") + money(n);

  let currentItems = [];
  let currentBuilds = [];
  let ledgerBuilds = [];
  let query = "";
  let category = "all";
  let stockReady = false;   // true once the server reports lifecycle data (stock.py installed)
  let reservations = [];

  const STAGE_LABELS = { ordered: "Ordered", received: "Received, untested", tested: "Tested", failed: "Failed test", returned: "Returned" };
  // Mirrors stock._TRANSITIONS. The server re-checks every move.
  const NEXT_STAGES = {
    ordered: [["received", "Mark received"], ["returned", "Mark returned"]],
    received: [["tested", "Passed bench test"], ["failed", "Failed bench test"], ["returned", "Mark returned"]],
    tested: [["failed", "Failed bench test"], ["returned", "Mark returned"]],
    failed: [["returned", "Mark returned"]],
    returned: [],
  };

  // ------------------------------------------------------------------
  // Tabs (ARIA tab pattern: arrows, Home and End move between tabs)
  // ------------------------------------------------------------------
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  function selectTab(tab, focus = false) {
    tabs.forEach(t => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $(t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
  }
  if (location.hash === "#ledger") selectTab($("tab-ledger"));
  if (location.hash === "#builds") selectTab($("tab-builds"));
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", e => {
      const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      selectTab(tabs[(next + tabs.length) % tabs.length], true);
    });
  });

  // ------------------------------------------------------------------
  // Summary
  // ------------------------------------------------------------------
  function renderSummary(summary, builds) {
    const units = summary.total_units || 0;
    $("inv-units").textContent = units.toLocaleString();
    const totalRam = (summary.ram_gb.DDR4 || 0) + (summary.ram_gb.DDR5 || 0) + (summary.ram_gb.DDR3 || 0);
    const totalSticks = (summary.ram_sticks.DDR4 || 0) + (summary.ram_sticks.DDR5 || 0) + (summary.ram_sticks.DDR3 || 0);
    $("inv-ram").textContent = totalRam ? `${totalRam} GB RAM across ${plural(totalSticks, "stick")}` : "No RAM";
    const costEl = $("inv-cost");
    const totalCost = summary.total_cost || 0;
    costEl.textContent = money(totalCost);
    costEl.classList.toggle("is-muted", totalCost === 0);
    const allocNote = summary.allocated_units ? ` · ${summary.allocated_units} in build` : "";
    const unpriced = currentItems.filter(costMissing).length;
    const costNote = $("inv-shelf-meta");
    costNote.textContent = unpriced
      ? `${plural(unpriced, "part")} without a cost entered`
      : `${plural(summary.distinct_items || 0, "line")}, ${plural(units, "unit")}${allocNote}`;
    costNote.classList.toggle("is-risk", unpriced > 0);
    $("count-parts").textContent = String(summary.distinct_items || 0);

    const list = builds || [];
    const best = list.length ? Math.max(...list.map(buildNet)) : null;
    const potential = $("inv-potential");
    potential.textContent = best === null ? "—" : signed(best);
    potential.classList.toggle("is-profit", best !== null && best > 0);
    $("inv-builds-count").textContent = list.length ? `Best of ${plural(list.length, "suggested build")}` : "No suggested builds";
    $("count-builds").textContent = String(list.length);

    const top = topBuild(list);
    const missing = $("inv-missing");
    missing.textContent = top ? String(top.missing_parts.length) : "—";
    missing.classList.toggle("is-muted", !top);
    $("inv-missing-note").textContent = top
      ? (top.missing_parts.length ? `${plural(top.missing_parts.length, "part")} to buy, about ${money(top.est_remaining_spend)}` : "Every slot is covered")
      : "Add parts to plan a build";
  }

  // A $0 cost is either free or never entered. Only an explicit flag marks it free.
  const costMissing = it => !(it.unit_cost > 0) && !it.cost_known;
  const buildNet = b => (typeof b.est_net_profit === "number"
    ? b.est_net_profit
    : b.est_local_sale - b.est_remaining_spend - (b.owned_cost || 0));
  const topBuild = list => (list && list.length ? list.reduce((a, b) => (buildNet(b) > buildNet(a) ? b : a)) : null);

  // The highest-margin build, shown under the parts table so it is not hidden behind a tab.
  function renderTopBuild(builds) {
    const el = $("top-build");
    const top = topBuild(builds);
    if (!top) { el.innerHTML = ""; return; }
    const net = buildNet(top);
    el.innerHTML = `<section class="top-build">
      <div class="top-build-head">
        <div>
          <p class="eyebrow">Best build from your shelf</p>
          <h2 class="section-title">${esc(top.title)}</h2>
          <p class="top-build-why">${esc(top.why || "")}</p>
        </div>
        <dl class="top-build-figs">
          <div><dt>Still to spend</dt><dd>${money(top.est_remaining_spend)}</dd></div>
          <div><dt>Local sale</dt><dd>${money(top.est_local_sale)}</dd></div>
          <div><dt>Net profit</dt><dd class="${net > 0 ? "good" : "bad"}">${signed(net)}</dd></div>
        </dl>
      </div>
      <div class="top-build-parts">
        ${top.owned_used.map(p => `<span class="part-chip have">${icon(p.split(":")[0])}${esc(p)}</span>`).join("")}
        ${top.missing_parts.map(m => `<span class="part-chip need" title="${esc(m.target)}">${icon(m.part)}${esc(m.part)} · ${money(m.budget)}</span>`).join("")}
      </div>
      ${(builds || []).length > 1 ? `<button type="button" class="link-button" data-show-builds>See all ${builds.length} suggested builds</button>` : ""}
    </section>`;
  }

  // ------------------------------------------------------------------
  // Parts table
  // ------------------------------------------------------------------
  function specs(it) {
    return [
      it.ram_type || "",
      it.platform && it.platform !== it.ram_type ? it.platform : "",
      it.capacity_gb ? `${it.capacity_gb} GB each, ${it.quantity * it.capacity_gb} GB total` : "",
      it.speed_mhz ? `${it.speed_mhz} MHz` : "",
    ].filter(Boolean).join(" · ");
  }

  function renderFilters() {
    const present = [...new Set(currentItems.map(it => it.category))];
    if (category !== "all" && !present.includes(category)) category = "all";
    $("cat-filter").innerHTML = present.length > 1
      ? ["all", ...present].map(c => `<button type="button" data-cat="${esc(c)}" aria-pressed="${c === category}">${c === "all" ? "All" : esc(CAT_LABELS[c] || c)}</button>`).join("")
      : "";
  }

  function renderItems() {
    renderFilters();
    const el = $("inv-list");
    if (!currentItems.length) {
      el.innerHTML = empty("ram", "Your shelf is empty",
        "Add the RAM, CPUs, boards and GPUs you own to get build plans around them.",
        `<button type="button" class="btn btn-primary" data-open-add>Add part</button>`);
      return;
    }
    const q = query.trim().toLowerCase();
    const items = currentItems.filter(it =>
      (category === "all" || it.category === category)
      && (!q || [it.name, it.notes, it.platform, it.ram_type, CAT_LABELS[it.category]].join(" ").toLowerCase().includes(q)));
    if (!items.length) {
      el.innerHTML = empty("search", "No parts match", "Try another search or category.");
      return;
    }
    el.innerHTML = `<div class="data-table-wrap"><table class="data-table">
      <thead><tr><th>Part</th><th>Specs</th><th class="r">Qty</th><th class="r">Unit cost</th><th class="r">Total</th><th><span class="visually-hidden">Actions</span></th></tr></thead>
      <tbody>${items.map(it => {
        const st = it.status || "available";
        const stTag = st === "in_build" ? " · In build" : st === "sold" ? " · Sold" : "";
        const stage = it.stage || "received";
        const stageTag = stockReady && st !== "sold" ? ` · ${STAGE_LABELS[stage] || stage}` : "";
        const reserved = stockReady ? reservations.filter(r => r.item_id === it.id).reduce((n, r) => n + (r.qty || 0), 0) : 0;
        const moves = stockReady && st !== "sold" ? NEXT_STAGES[stage] || [] : [];
        const stageMenu = moves.length
          ? `<select class="stage-select" data-stage aria-label="Change stage of ${esc(it.name)}"><option value="">Stage…</option>${moves.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select>`
          : "";
        return `
        <tr data-id="${esc(it.id)}"${st !== "available" ? ' style="opacity:0.68;"' : ""}>
          <td><div class="part-cell"><span class="part-icon">${icon(it.category)}</span>
            <span><strong>${esc(it.name)}</strong><small>${esc(CAT_LABELS[it.category] || it.category)}${esc(stTag)}${esc(stageTag)}${reserved ? ` · ${reserved} reserved` : ""}${it.notes ? " · " + esc(it.notes) : ""}</small></span></div></td>
          <td class="spec-text">${esc(specs(it)) || '<span class="muted">—</span>'}</td>
          <td class="r"><span class="qty-stepper">
            <button type="button" class="btn btn-ghost btn-sm btn-icon" data-delta="-1" aria-label="Decrease quantity of ${esc(it.name)}"${it.quantity <= 1 || st !== "available" ? " disabled" : ""}>−</button>
            <span class="num">${it.quantity}</span>
            <button type="button" class="btn btn-ghost btn-sm btn-icon" data-delta="1" aria-label="Increase quantity of ${esc(it.name)}"${st !== "available" ? " disabled" : ""}>+</button>
          </span></td>
          <td class="r num">${costMissing(it)
            ? `<button type="button" class="cost-missing" data-edit="1" title="No cost entered. Click to add one.">Add cost</button>`
            : it.unit_cost > 0 ? money(it.unit_cost) : '<span class="free-tag">Free</span>'}</td>
          <td class="r num">${costMissing(it) ? '<span class="muted">—</span>' : money(it.unit_cost * it.quantity)}</td>
          <td class="shrink"><div class="row-actions">
            ${stageMenu}
            <button type="button" class="btn btn-ghost btn-sm" data-edit="1">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm btn-icon danger" data-del="1" aria-label="Remove ${esc(it.name)}" title="Remove">
              <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>
            </button>
          </div></td>
        </tr>`;
      }).join("")}</tbody></table></div>`;
  }

  // ------------------------------------------------------------------
  // Suggested builds: one row each, expanding to the parts
  // ------------------------------------------------------------------
  function renderBuilds(builds) {
    currentBuilds = builds || [];
    const el = $("builds-list");
    if (!currentBuilds.length) {
      el.innerHTML = empty("build", "No build plans yet", "Add at least one part to see complete PCs you could build around it.");
      return;
    }
    el.innerHTML = `<div class="build-list">${currentBuilds.map((b, i) => {
      const margin = typeof b.est_net_profit === "number"
        ? b.est_net_profit
        : b.est_local_sale - b.est_remaining_spend - (b.owned_cost || 0);
      const warnHtml = Array.isArray(b.compat_warnings) && b.compat_warnings.length
        ? `<p class="error" style="margin:0 0 10px;">${esc(b.compat_warnings.join(" · "))}</p>`
        : "";
      const held = stockReady && reservations.some(r => r.build_key === buildKey(b));
      const reserveBtn = stockReady && Array.isArray(b.owned_item_ids) && b.owned_item_ids.length
        ? held
          ? `<button type="button" class="btn btn-sm" data-release-build="${i}">Release reserved parts</button>`
          : `<button type="button" class="btn btn-sm" data-reserve-build="${i}">Reserve parts</button>`
        : "";
      const startBtn = Array.isArray(b.owned_item_ids) && b.owned_item_ids.length
        ? `<div class="build-actions" style="margin-top:12px;"><button type="button" class="btn btn-primary btn-sm" data-start-build="${i}">Start build &amp; allocate parts</button> ${reserveBtn}</div>`
        : "";
      return `
        <details class="build-item"${i === 0 ? " open" : ""}>
          <summary>
            <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>
            <div><h3>${esc(b.title)}</h3><span class="tier">${esc(b.tier)} · ${plural(b.owned_used.length, "part")} owned (${money(b.owned_cost || 0)}), ${b.missing_parts.length} to buy</span></div>
            <span class="build-fig"><span>Still to spend</span><strong>${money(b.est_remaining_spend)}</strong></span>
            <span class="build-fig"><span>Local sale${b.sale_source === "calibrated" ? " (cal.)" : ""}</span><strong>${money(b.est_local_sale)}</strong></span>
            <span class="build-fig margin-fig"><span>Net profit</span><strong class="${margin > 0 ? "good" : "bad"}">${signed(margin)}</strong></span>
          </summary>
          <div class="build-body">
            ${warnHtml}
            <p class="build-why">${esc(b.why)}</p>
            <div>
              <h4>From your inventory</h4>
              <ul class="build-parts">${b.owned_used.map(x => `<li><span class="have">${esc(x)}</span></li>`).join("")}</ul>
            </div>
            <div>
              <h4>To buy</h4>
              <ul class="build-parts">${b.missing_parts.map(m => `<li><span class="need"><strong>${esc(m.part)}</strong> ${esc(m.target)}</span><span class="num">${money(m.budget)}</span></li>`).join("") || '<li class="muted">Nothing, every slot is covered</li>'}</ul>
            </div>
            ${startBtn}
          </div>
        </details>`;
    }).join("")}</div>`;
  }

  // ------------------------------------------------------------------
  // Lifecycle, return windows and reservations (stock.py)
  // ------------------------------------------------------------------
  const buildKey = b => String(b.build_key || b.title || "");

  function renderLifecycle(lifecycle, queue) {
    const strip = $("lifecycle-strip");
    strip.hidden = !lifecycle;
    if (lifecycle) {
      const parts = [
        ["free", "Free to plan"], ["received", "Untested"], ["tested", "Tested"], ["reserved", "Reserved"],
        ["ordered", "On order"], ["installed", "In builds"], ["failed", "Failed"], ["returned", "Returned"],
      ].filter(([k]) => lifecycle[k]);
      strip.innerHTML = parts.length
        ? parts.map(([k, label]) => `<span class="lifecycle-chip is-${k}"><strong class="num">${lifecycle[k]}</strong> ${label}</span>`).join("")
        : `<span class="muted">No units tracked yet.</span>`;
    }
    const box = $("return-queue");
    const rows = Array.isArray(queue) ? queue : [];
    box.hidden = !rows.length;
    box.innerHTML = rows.length
      ? `<span><strong>Return window open.</strong> Bench test these before the deadline: ${rows.slice(0, 5).map(r =>
          `${esc(r.name)} (${r.days_left < 0 ? "deadline passed" : r.days_left === 0 ? "due today" : plural(r.days_left, "day") + " left"})`).join(", ")}${rows.length > 5 ? `, and ${rows.length - 5} more` : ""}.</span>`
      : "";
  }

  function renderReservations() {
    const el = $("reservations-list");
    if (!stockReady || !reservations.length) { el.innerHTML = ""; return; }
    const byBuild = {};
    reservations.forEach(r => { (byBuild[r.build_key] = byBuild[r.build_key] || []).push(r); });
    el.innerHTML = `<h3 class="eyebrow" style="margin-top:18px;">Reserved parts</h3>
      <div class="data-table-wrap"><table class="data-table">
      <thead><tr><th>Build</th><th>Parts held</th><th>Expires</th><th><span class="visually-hidden">Actions</span></th></tr></thead>
      <tbody>${Object.entries(byBuild).map(([key, lines]) => `
        <tr><td><strong>${esc(key)}</strong></td>
          <td>${lines.map(l => `${l.qty} × ${esc(l.name)}`).join(", ")}</td>
          <td>${esc(lines[0].expires_at || "No expiry")}</td>
          <td class="shrink"><button type="button" class="btn btn-ghost btn-sm" data-release-key="${esc(key)}">Release</button></td></tr>`).join("")}
      </tbody></table></div>`;
  }

  // ------------------------------------------------------------------
  // eBay matches
  // ------------------------------------------------------------------
  function renderPurchases(purchases, scanLoaded) {
    const el = $("purchases-list");
    if (!scanLoaded) {
      $("count-matches").textContent = "—";
      $("purchases-meta").textContent = "Match your shelf against the deals in the latest eBay scan.";
      el.innerHTML = empty("search", "No scan loaded", "Run a match to cross-reference live listings with your shelf.",
        `<button type="button" class="btn" data-run-match>Match against eBay scan</button>`);
      return;
    }
    $("count-matches").textContent = String(purchases.length);
    $("purchases-meta").textContent = `${plural(purchases.length, "deal")} from the latest scan fit your shelf. Only listings that pass the deal rule are matched.`;
    if (!purchases.length) {
      el.innerHTML = empty("search", "No matches", eligibleDeals
        ? `None of the ${plural(eligibleDeals, "current deal")} fits a missing slot on your shelf.`
        : "The latest scan has no listings that pass the deal rule, so there is nothing to match.");
      return;
    }
    el.innerHTML = `<div class="match-grid">${purchases.map(p => {
      const cost = p.price + p.shipping + (p.tax || 0);
      const img = imageUrl(p.image_url, 300);
      const title = p.listing_url ? `<a href="${safeUrl(p.listing_url)}" target="_blank" rel="noopener noreferrer">${esc(p.title)}</a>` : esc(p.title);
      return `
      <article class="match">
        <div class="part-cell">
          <span class="thumb-box">${img ? `<img src="${img}" alt="" loading="lazy" referrerpolicy="no-referrer">` : icon(p.search)}</span>
          <span class="r-meta">${esc([p.search, p.post_date].filter(Boolean).join(" · "))}</span>
        </div>
        <h3>${title}</h3>
        <ul class="match-reasons">${p.reasons.map(r => `<li>${esc(r)}</li>`).join("")}</ul>
        ${p.fit_status ? `<p class="hint">${p.completes_build ? "Completes a verified build" : `Fit: ${esc(String(p.fit_status).replace(/_/g, " "))}`}</p>` : ""}
        <dl class="deal-figures">
          <div><dt>Cash to finish</dt><dd>${money(typeof p.cash_to_finish === "number" ? p.cash_to_finish : cost)}</dd></div>
          <div><dt>Shelf flip</dt><dd class="${(p.local_profit || 0) >= 120 ? "good" : ""}">${typeof p.local_profit === "number" ? signed(p.local_profit) : money(p.parts_value)}</dd></div>
          <div><dt>Max BIN</dt><dd>${p.max_buy_price ? money(p.max_buy_price) : signed(p.profit)}</dd></div>
        </dl>
      </article>`;
    }).join("")}</div>`;
  }

  function renderPlan(plan) {
    const el = $("plan-next");
    const next = plan && Array.isArray(plan.next_missing) ? plan.next_missing : [];
    el.innerHTML = next.length
      ? `<h3 class="eyebrow" style="margin-top:18px;">Still missing</h3><ul class="plain-list">${next.slice(0, 8).map(n =>
          `<li><span><strong>${esc(n.slot)}</strong> ${esc(n.target || "")}<small>${esc(n.build_key || "")}</small></span><span class="num">${typeof n.max_delivered === "number" ? `at most ${money(n.max_delivered)} delivered` : typeof n.estimated_budget === "number" ? money(n.estimated_budget) : ""}</span></li>`).join("")}</ul>`
      : "";
  }

  // ------------------------------------------------------------------
  // Completed builds ledger
  // ------------------------------------------------------------------
  function renderLedger(builds, summary) {
    ledgerBuilds = builds || [];
    const sold = summary.sold_count || 0;
    const realized = summary.realized_profit || 0;
    const realizedEl = $("inv-realized");
    realizedEl.textContent = signed(realized);
    realizedEl.classList.toggle("is-profit", realized > 0);
    realizedEl.classList.toggle("is-muted", realized === 0);
    const dtsText = summary.avg_days_to_sell != null ? ` · avg ${summary.avg_days_to_sell}d to sell` : "";
    $("ledger-meta").textContent = `${sold} sold of ${plural(summary.total_builds || 0, "build")}${dtsText}`;
    $("ledger-summary").textContent = ledgerBuilds.length
      ? `${sold} sold of ${plural(summary.total_builds || 0, "build")} · ${money(realized)} realized profit${dtsText}`
      : "Record assembled PCs and local cash sales to track real profit.";
    $("count-ledger").textContent = String(ledgerBuilds.length);
    const el = $("ledger-list");
    if (!ledgerBuilds.length) {
      el.innerHTML = empty("case", "No builds logged", "Log a build when you assemble a PC, then mark it sold.",
        `<button type="button" class="btn" data-open-build>Log build</button>`);
      return;
    }
    el.innerHTML = `<div class="data-table-wrap"><table class="data-table">
      <thead><tr><th>Build</th><th>Status</th><th class="r">Cost</th><th class="r">Sale</th><th class="r">Net</th><th><span class="visually-hidden">Actions</span></th></tr></thead>
      <tbody>${ledgerBuilds.map(b => `
        <tr data-build-id="${esc(b.id)}">
          <td><div class="part-cell"><span class="part-icon">${icon("case")}</span>
            <span><strong>${esc(b.name)}</strong>${b.parts_summary ? `<small>${esc(b.parts_summary)}</small>` : ""}</span></div></td>
          <td><span class="status-text ${esc(b.status)}">${esc(STATUS_LABELS[b.status] || b.status)}${b.status === "sold" && b.days_to_sell != null ? ` · ${b.days_to_sell}d` : ""}</span></td>
          <td class="r num">${money(b.total_cost)}</td>
          <td class="r num">${b.sale_price > 0 ? money(b.sale_price) : '<span class="muted">—</span>'}</td>
          <td class="r num">${b.net_profit !== null && b.net_profit !== undefined ? `<span class="${b.net_profit >= 0 ? "good" : "bad"}">${signed(b.net_profit)}</span>` : '<span class="muted">—</span>'}</td>
          <td class="shrink"><div class="row-actions">
            ${b.status !== "sold" ? `<button type="button" class="btn btn-ghost btn-sm" data-mark-sold="1">Mark sold</button>` : ""}
            <button type="button" class="btn btn-ghost btn-sm" data-edit-build="1">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm btn-icon danger" data-del-build="1" aria-label="Delete ${esc(b.name)}" title="Delete">
              <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>
            </button>
          </div></td>
        </tr>`).join("")}</tbody></table></div>`;
  }

  // ------------------------------------------------------------------
  // Data
  // ------------------------------------------------------------------
  let eligibleDeals = 0;

  function applyInventory(data) {
    stockReady = !!data.lifecycle;
    reservations = Array.isArray(data.reservations) ? data.reservations : [];
    renderLifecycle(data.lifecycle, data.return_queue);
    renderReservations();
    currentItems = data.items || [];
    renderSummary(data.summary, data.builds);
    renderItems();
    renderBuilds(data.builds);
    renderTopBuild(data.builds);
  }

  async function loadAll(runScan = false) {
    const res = await fetch("/api/inventory");
    applyInventory(await res.json());

    const bldRes = await fetch("/api/builds");
    if (bldRes.ok) {
      const bld = await bldRes.json();
      renderLedger(bld.builds || [], bld.summary || {});
    }

    const recRes = await fetch("/api/inventory/recommendations" + (runScan ? "?scan=1" : ""));
    const rec = await recRes.json();
    eligibleDeals = rec.eligible_deals || 0;
    renderPurchases(rec.purchases || [], rec.scan_loaded);
    renderPlan(rec.plan);
  }

  async function send(url, method, body) {
    const res = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = {};
    try { data = await res.json(); } catch { /* empty body */ }
    return { ok: res.ok, data };
  }

  // ------------------------------------------------------------------
  // Drawers
  // ------------------------------------------------------------------
  const partDrawer = $("part-drawer");
  const buildDrawer = $("build-drawer");
  let editingItem = null;
  let editingBuild = null;

  function openDrawer(dialog, focusId) {
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    if (focusId) $(focusId).focus();
  }
  function closeDrawer(dialog) {
    if (typeof dialog.close === "function") dialog.close();
    else dialog.removeAttribute("open");
  }
  document.querySelectorAll("dialog [data-close]").forEach(b => b.addEventListener("click", () => closeDrawer(b.closest("dialog"))));
  // A click on the dimmed backdrop closes the drawer.
  [partDrawer, buildDrawer].forEach(d => d.addEventListener("click", e => { if (e.target === d) closeDrawer(d); }));

  function openPartDrawer(item = null) {
    editingItem = item;
    $("inv-form").reset();
    $("inv-error").textContent = "";
    $("part-drawer-title").textContent = item ? "Edit part" : "Add part";
    $("inv-submit").textContent = item ? "Save changes" : "Add to inventory";
    $("inv-qty").value = item ? item.quantity : 1;
    $("inv-unit-cost").value = item && item.unit_cost > 0 ? item.unit_cost : "";
    $("inv-free").checked = !!(item && item.cost_known && !(item.unit_cost > 0));
    if (item) {
      $("inv-name").value = item.name;
      $("inv-category").value = item.category;
      $("inv-cap").value = item.capacity_gb || "";
      $("inv-platform").value = item.platform || "";
      $("inv-notes").value = item.notes || "";
    }
    openDrawer(partDrawer, "inv-name");
  }

  function openBuildDrawer(build = null, markSold = false) {
    editingBuild = build;
    $("ledger-form").reset();
    $("ledger-error").textContent = "";
    $("build-drawer-title").textContent = markSold ? "Mark build sold" : build ? "Edit build" : "Log build";
    $("bld-submit").textContent = build ? "Save changes" : "Log build";
    if (build) {
      $("bld-name").value = build.name;
      $("bld-status").value = markSold ? "sold" : build.status;
      $("bld-parts").value = build.parts_summary || "";
      $("bld-parts-cost").value = build.parts_cost || 0;
      $("bld-extra-cost").value = build.extra_cost || 0;
      $("bld-sale-price").value = build.sale_price || 0;
    }
    openDrawer(buildDrawer, markSold ? "bld-sale-price" : "bld-name");
  }

  $("add-part").addEventListener("click", () => openPartDrawer());
  $("log-build").addEventListener("click", () => openBuildDrawer());
  document.addEventListener("click", e => {
    if (e.target.closest("[data-open-add]")) openPartDrawer();
    if (e.target.closest("[data-show-builds]")) selectTab($("tab-builds"), true);
    if (e.target.closest("[data-open-build]")) openBuildDrawer();
    if (e.target.closest("[data-run-match]")) $("match-scan").click();
  });

  $("inv-form").addEventListener("submit", async e => {
    e.preventDefault();
    $("inv-error").textContent = "";
    const typedPlatform = $("inv-platform").value.trim();
    const keepPlatform = !editingItem
      || typedPlatform.toUpperCase() !== String(editingItem.platform || "").toUpperCase()
      || editingItem.platform_source === "manual";
    const payload = {
      category: $("inv-category").value,
      name: $("inv-name").value.trim(),
      quantity: Number($("inv-qty").value || 1),
      unit_cost: Number($("inv-unit-cost").value || 0),
      cost_known: $("inv-free").checked || Number($("inv-unit-cost").value || 0) > 0,
      capacity_gb: $("inv-cap").value ? Number($("inv-cap").value) : null,
      platform: keepPlatform ? typedPlatform : "",
      notes: $("inv-notes").value.trim(),
    };
    // On edit, a blank RAM type lets the server detect it again from the new name.
    const { ok, data } = editingItem
      ? await send(`/api/inventory/${encodeURIComponent(editingItem.id)}`, "PUT", { ...payload, ram_type: "" })
      : await send("/api/inventory", "POST", payload);
    if (!ok) {
      $("inv-error").textContent = data.error || "Could not save the part.";
      return;
    }
    $("inv-status").textContent = `· ${editingItem ? "Saved" : "Added"} ${data.item.name}`;
    closeDrawer(partDrawer);
    applyInventory(data);
  });

  $("ledger-form").addEventListener("submit", async e => {
    e.preventDefault();
    $("ledger-error").textContent = "";
    const payload = {
      name: $("bld-name").value.trim(),
      status: $("bld-status").value,
      parts_summary: $("bld-parts").value.trim(),
      parts_cost: Number($("bld-parts-cost").value || 0),
      extra_cost: Number($("bld-extra-cost").value || 0),
      sale_price: Number($("bld-sale-price").value || 0),
    };
    if (payload.status === "sold" && !(payload.sale_price > 0)) {
      $("ledger-error").textContent = "Enter the sale price for a sold build.";
      $("bld-sale-price").focus();
      return;
    }
    const { ok, data } = editingBuild
      ? await send(`/api/builds/${encodeURIComponent(editingBuild.id)}`, "PUT", payload)
      : await send("/api/builds", "POST", payload);
    if (!ok) {
      $("ledger-error").textContent = data.error || "Could not save the build.";
      return;
    }
    closeDrawer(buildDrawer);
    renderLedger(data.builds, data.summary);
    if (data.inventory) applyInventory(data.inventory);
  });

  async function reserveBuild(plan) {
    const counts = {};
    // owned_item_ids holds {id, qty} entries; older plans used bare id strings.
    (plan.owned_item_ids || []).forEach(entry => {
      const id = typeof entry === "string" ? entry : entry && entry.id;
      if (id) counts[id] = (counts[id] || 0) + (typeof entry === "string" ? 1 : Math.max(1, Number(entry.qty) || 1));
    });
    const { ok, data } = await send("/api/reservations", "POST", {
      build_key: buildKey(plan),
      allocations: Object.entries(counts).map(([id, qty]) => ({ id, qty })),
    });
    $("inv-status").textContent = ok
      ? `· Reserved shelf parts for "${plan.title}".`
      : `· ${data.error || "Could not reserve these parts."}`;
    if (ok) applyInventory(data);
  }

  async function releaseBuild(key) {
    const { ok, data } = await send("/api/reservations", "DELETE", { build_key: key });
    $("inv-status").textContent = ok ? `· Released parts held for "${key}".` : `· ${data.error || "Could not release."}`;
    if (ok) applyInventory(data);
  }

  $("reservations-list").addEventListener("click", e => {
    const btn = e.target.closest("[data-release-key]");
    if (btn) releaseBuild(btn.dataset.releaseKey);
  });

  $("builds-list").addEventListener("click", async e => {
    const reserveBtn = e.target.closest("[data-reserve-build]");
    if (reserveBtn) {
      const plan = currentBuilds[Number(reserveBtn.dataset.reserveBuild)];
      if (plan) { reserveBtn.disabled = true; await reserveBuild(plan); }
      return;
    }
    const releaseBtn = e.target.closest("[data-release-build]");
    if (releaseBtn) {
      const plan = currentBuilds[Number(releaseBtn.dataset.releaseBuild)];
      if (plan) { releaseBtn.disabled = true; await releaseBuild(buildKey(plan)); }
      return;
    }
    const btn = e.target.closest("[data-start-build]");
    if (!btn) return;
    const plan = currentBuilds[Number(btn.dataset.startBuild)];
    if (!plan) return;
    btn.disabled = true;
    const { ok, data } = await send("/api/builds", "POST", {
      name: plan.title,
      status: "building",
      gpu_model: plan.gpu_model || "",
      platform: plan.platform || "",
      item_ids: plan.owned_item_ids || [],
      extra_cost: plan.est_remaining_spend || 0,
    });
    btn.disabled = false;
    if (!ok) {
      $("inv-status").textContent = `· ${data.error || "Could not start build."}`;
      return;
    }
    $("inv-status").textContent = `· Started build "${data.build.name}" and allocated shelf parts.`;
    renderLedger(data.builds, data.summary);
    if (data.inventory) applyInventory(data.inventory);
    selectTab($("tab-ledger"));
  });

  // ------------------------------------------------------------------
  // Table actions
  // ------------------------------------------------------------------
  $("inv-search").addEventListener("input", e => { query = e.target.value; renderItems(); });
  $("cat-filter").addEventListener("click", e => {
    const b = e.target.closest("[data-cat]");
    if (!b) return;
    category = b.dataset.cat;
    renderItems();
  });

  $("inv-list").addEventListener("change", async e => {
    const select = e.target.closest("[data-stage]");
    const row = select && select.closest("tr[data-id]");
    if (!row || !select.value) return;
    const item = currentItems.find(x => x.id === row.dataset.id);
    const stage = select.value;
    let qty = null;
    if (item && item.quantity > 1) {
      const entered = window.prompt(`How many of ${item.quantity} units move to "${STAGE_LABELS[stage]}"?`, String(item.quantity));
      if (entered === null) { select.value = ""; return; }
      qty = Number(entered);
      if (!Number.isInteger(qty) || qty < 1 || qty > item.quantity) {
        $("inv-status").textContent = `· Enter a whole number from 1 to ${item.quantity}.`;
        select.value = "";
        return;
      }
      if (qty === item.quantity) qty = null;
    }
    const body = { stage };
    if (qty) body.qty = qty;
    if (stage === "tested" || stage === "failed") {
      body.test_result = { status: stage === "tested" ? "pass" : "fail", tested_at: Date.now() / 1000 };
    }
    select.disabled = true;
    const { ok, data } = await send(`/api/inventory/${encodeURIComponent(row.dataset.id)}/stage`, "POST", body);
    if (!ok) {
      $("inv-status").textContent = `· ${data.error || "Could not change the stage."}`;
      select.disabled = false;
      select.value = "";
      return;
    }
    const released = (data.released_reservations || []).length;
    $("inv-status").textContent = `· ${item ? item.name : "Part"} is now ${STAGE_LABELS[stage].toLowerCase()}${released ? `. Released ${plural(released, "reservation")}` : ""}.`;
    applyInventory(data);
  });

  $("inv-list").addEventListener("click", async e => {
    const btn = e.target.closest("button");
    const row = btn && btn.closest("tr[data-id]");
    if (!row) return;
    const item = currentItems.find(x => x.id === row.dataset.id);
    if (!item) return;
    if (btn.dataset.edit) { openPartDrawer(item); return; }
    if (btn.dataset.del) {
      if (!confirm(`Remove ${item.name} from inventory?`)) return;
      const { ok, data } = await send(`/api/inventory/${encodeURIComponent(item.id)}`, "DELETE");
      if (ok) {
        applyInventory(data);
        $("inv-status").textContent = `· Removed ${item.name}.`;
      } else {
        $("inv-status").textContent = `· ${data.error || `Could not remove ${item.name}.`}`;
      }
      return;
    }
    const nextQty = item.quantity + Number(btn.dataset.delta || 0);
    if (!btn.dataset.delta || nextQty < 1) return;
    const { ok, data } = await send(`/api/inventory/${encodeURIComponent(item.id)}`, "PUT", { quantity: nextQty });
    if (ok) applyInventory(data);
  });

  $("ledger-list").addEventListener("click", async e => {
    const btn = e.target.closest("button");
    const row = btn && btn.closest("[data-build-id]");
    if (!row) return;
    const build = ledgerBuilds.find(b => b.id === row.dataset.buildId);
    if (!build) return;
    if (btn.dataset.markSold) { openBuildDrawer(build, true); return; }
    if (btn.dataset.editBuild) { openBuildDrawer(build); return; }
    if (btn.dataset.delBuild) {
      if (!confirm(`Delete ${build.name}?`)) return;
      const { ok, data } = await send(`/api/builds/${encodeURIComponent(build.id)}`, "DELETE");
      if (ok) {
        renderLedger(data.builds, data.summary);
        if (data.inventory) applyInventory(data.inventory);
      }
    }
  });

  $("match-scan").addEventListener("click", async () => {
    const btn = $("match-scan");
    btn.disabled = true;
    $("inv-status").textContent = "· Scanning eBay and matching against your shelf…";
    try {
      await loadAll(true);
      $("inv-status").textContent = "· Matched against the latest eBay scan";
      selectTab($("tab-matches"));
    } catch {
      $("inv-status").textContent = "· Scan match failed. Check the eBay API keys.";
    } finally {
      btn.disabled = false;
    }
  });

  // Placeholder rows until the first answer arrives.
  $("inv-list").innerHTML = `<div class="data-table-wrap sk-table" aria-busy="true" aria-label="Loading parts">${Array.from({ length: 4 }, () => `
    <div class="sk-row"><span class="skeleton" style="width:38px;height:38px;border-radius:10px"></span>
      <span class="sk-stack"><span class="skeleton sk-line" style="width:180px"></span><span class="skeleton sk-line" style="width:90px;margin-top:6px"></span></span>
      <span class="skeleton sk-line" style="width:120px;margin-left:auto"></span></div>`).join("")}</div>`;
  loadAll(false);
})();
