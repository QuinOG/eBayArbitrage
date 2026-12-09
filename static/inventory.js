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
    $("inv-cost").textContent = money(summary.total_cost || 0);
    $("inv-shelf-meta").textContent = `${plural(summary.distinct_items || 0, "line")}, ${plural(units, "unit")}`;
    $("count-parts").textContent = String(summary.distinct_items || 0);

    const list = builds || [];
    const buildNet = b => (typeof b.est_net_profit === "number"
      ? b.est_net_profit
      : b.est_local_sale - b.est_remaining_spend - (b.owned_cost || 0));
    const best = list.length ? Math.max(...list.map(buildNet)) : null;
    const potential = $("inv-potential");
    potential.textContent = best === null ? "—" : signed(best);
    potential.classList.toggle("is-profit", best !== null && best > 0);
    $("inv-builds-count").textContent = list.length ? `Across ${plural(list.length, "suggested build")}` : "No suggested builds";
    $("count-builds").textContent = String(list.length);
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
      <tbody>${items.map(it => `
        <tr data-id="${esc(it.id)}">
          <td><div class="part-cell"><span class="part-icon">${icon(it.category)}</span>
            <span><strong>${esc(it.name)}</strong><small>${esc(CAT_LABELS[it.category] || it.category)}${it.notes ? " · " + esc(it.notes) : ""}</small></span></div></td>
          <td class="spec-text">${esc(specs(it)) || '<span class="muted">—</span>'}</td>
          <td class="r"><span class="qty-stepper">
            <button type="button" class="btn btn-ghost btn-sm btn-icon" data-delta="-1" aria-label="Decrease quantity of ${esc(it.name)}"${it.quantity <= 1 ? " disabled" : ""}>−</button>
            <span class="num">${it.quantity}</span>
            <button type="button" class="btn btn-ghost btn-sm btn-icon" data-delta="1" aria-label="Increase quantity of ${esc(it.name)}">+</button>
          </span></td>
          <td class="r num">${money(it.unit_cost)}</td>
          <td class="r num">${money(it.unit_cost * it.quantity)}</td>
          <td class="shrink"><div class="row-actions">
            <button type="button" class="btn btn-ghost btn-sm" data-edit="1">Edit</button>
            <button type="button" class="btn btn-ghost btn-sm btn-icon danger" data-del="1" aria-label="Remove ${esc(it.name)}" title="Remove">
              <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>
            </button>
          </div></td>
        </tr>`).join("")}</tbody></table></div>`;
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
      return `
        <details class="build-item"${i === 0 ? " open" : ""}>
          <summary>
            <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>
            <div><h3>${esc(b.title)}</h3><span class="tier">${esc(b.tier)} · ${plural(b.owned_used.length, "part")} owned, ${b.missing_parts.length} to buy</span></div>
            <span class="build-fig"><span>Still to spend</span><strong>${money(b.est_remaining_spend)}</strong></span>
            <span class="build-fig"><span>Local sale</span><strong>${money(b.est_local_sale)}</strong></span>
            <span class="build-fig margin-fig"><span>Net profit</span><strong class="${margin > 0 ? "good" : "bad"}">${signed(margin)}</strong></span>
          </summary>
          <div class="build-body">
            <p class="build-why">${esc(b.why)}</p>
            <div>
              <h4>From your inventory</h4>
              <ul class="build-parts">${b.owned_used.map(x => `<li><span class="have">${esc(x)}</span></li>`).join("")}</ul>
            </div>
            <div>
              <h4>To buy</h4>
              <ul class="build-parts">${b.missing_parts.map(m => `<li><span class="need"><strong>${esc(m.part)}</strong> ${esc(m.target)}</span><span class="num">${money(m.budget)}</span></li>`).join("") || '<li class="muted">Nothing, every slot is covered</li>'}</ul>
            </div>
          </div>
        </details>`;
    }).join("")}</div>`;
  }

  // ------------------------------------------------------------------
  // eBay matches
  // ------------------------------------------------------------------
  function renderPurchases(purchases, scanLoaded) {
    const el = $("purchases-list");
    if (!scanLoaded) {
      $("count-matches").textContent = "—";
      $("purchases-meta").textContent = "Match against the latest eBay scan to find listings that fill your missing slots.";
      el.innerHTML = empty("search", "No scan loaded", "Run a match to cross-reference live listings with your shelf.",
        `<button type="button" class="btn" data-run-match>Match against eBay scan</button>`);
      return;
    }
    $("count-matches").textContent = String(purchases.length);
    $("purchases-meta").textContent = `${plural(purchases.length, "listing")} from the latest scan fit your shelf.`;
    if (!purchases.length) {
      el.innerHTML = empty("search", "No matches", "No active listings fit your shelf within strict price bounds.");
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
        <dl class="deal-figures">
          <div><dt>Cost</dt><dd>${money(cost)}</dd></div>
          <div><dt>Local flip</dt><dd class="${(p.local_profit || 0) >= 120 ? "good" : ""}">${typeof p.local_profit === "number" ? signed(p.local_profit) : money(p.parts_value)}</dd></div>
          <div><dt>Max buy</dt><dd>${p.max_buy_price ? money(p.max_buy_price) : signed(p.profit)}</dd></div>
        </dl>
      </article>`;
    }).join("")}</div>`;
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
    $("ledger-meta").textContent = `${sold} sold of ${plural(summary.total_builds || 0, "build")}`;
    $("ledger-summary").textContent = ledgerBuilds.length
      ? `${sold} sold of ${plural(summary.total_builds || 0, "build")} · ${money(realized)} realized profit`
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
          <td><span class="status-text ${esc(b.status)}">${esc(STATUS_LABELS[b.status] || b.status)}</span></td>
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
  function applyInventory(data) {
    currentItems = data.items || [];
    renderSummary(data.summary, data.builds);
    renderItems();
    renderBuilds(data.builds);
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
    renderPurchases(rec.purchases || [], rec.scan_loaded);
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
    $("inv-unit-cost").value = item ? item.unit_cost : 0;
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
    if (e.target.closest("[data-open-build]")) openBuildDrawer();
    if (e.target.closest("[data-run-match]")) $("match-scan").click();
  });

  $("inv-form").addEventListener("submit", async e => {
    e.preventDefault();
    $("inv-error").textContent = "";
    const payload = {
      category: $("inv-category").value,
      name: $("inv-name").value.trim(),
      quantity: Number($("inv-qty").value || 1),
      unit_cost: Number($("inv-unit-cost").value || 0),
      capacity_gb: $("inv-cap").value ? Number($("inv-cap").value) : null,
      platform: $("inv-platform").value.trim(),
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
      if (ok) applyInventory(data);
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
      if (ok) renderLedger(data.builds, data.summary);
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

  loadAll(false);
})();
