(function () {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[c]));
  const money = n => (Number(n) < 0 ? "-$" : "$") + Math.abs(Number(n) || 0).toFixed(2);

  const CAT_LABELS = {
    ram: "RAM", cpu: "CPU", mobo: "Motherboard", gpu: "GPU",
    storage: "Storage", psu: "PSU", case: "Case", cooler: "Cooler",
  };

  function renderSummary(summary, builds) {
    $("inv-units").textContent = String(summary.total_units || 0);
    const totalRam = (summary.ram_gb.DDR4 || 0) + (summary.ram_gb.DDR5 || 0) + (summary.ram_gb.DDR3 || 0);
    const totalSticks = (summary.ram_sticks.DDR4 || 0) + (summary.ram_sticks.DDR5 || 0) + (summary.ram_sticks.DDR3 || 0);
    $("inv-ram").textContent = totalRam ? `${totalRam} GB (${totalSticks}x)` : "0 GB";
    $("inv-cost").textContent = money(summary.total_cost || 0);
    $("inv-builds-count").textContent = String((builds || []).length);
    $("inv-shelf-meta").textContent = `${summary.distinct_items} line${summary.distinct_items === 1 ? "" : "s"} · ${summary.total_units} unit${summary.total_units === 1 ? "" : "s"}`;
  }

  function renderItems(items) {
    const el = $("inv-list");
    if (!items.length) {
      el.innerHTML = `<p class="empty">No parts in your inventory yet. Add your RAM, CPUs, boards, or GPUs on the left.</p>`;
      return;
    }
    el.innerHTML = items.map(it => {
      const badges = [
        CAT_LABELS[it.category] || it.category,
        it.ram_type || "",
        it.platform || "",
        it.capacity_gb ? `${it.quantity * it.capacity_gb}GB total` : "",
        it.speed_mhz ? `${it.speed_mhz} MHz` : "",
      ].filter(Boolean);
      return `
        <article class="inv-item" data-id="${esc(it.id)}">
          <div class="inv-item-main">
            <div class="inv-item-head">
              <strong>${esc(it.name)}</strong>
              <span class="inv-qty-badge">×${it.quantity}</span>
            </div>
            <div class="inv-badges">${badges.map(b => `<span class="inv-tag">${esc(b)}</span>`).join("")}</div>
            ${it.notes ? `<p class="inv-notes">${esc(it.notes)}</p>` : ""}
          </div>
          <div class="inv-item-side">
            <span class="num inv-item-cost">${money(it.unit_cost * it.quantity)}</span>
            <div class="inv-item-controls">
              <button type="button" class="inv-mini" data-delta="-1" aria-label="Decrease quantity">−</button>
              <button type="button" class="inv-mini" data-delta="1" aria-label="Increase quantity">+</button>
              <button type="button" class="inv-mini danger" data-del="1" aria-label="Remove item">×</button>
            </div>
          </div>
        </article>`;
    }).join("");
  }

  function renderBuilds(builds) {
    const el = $("builds-list");
    if (!builds.length) {
      el.innerHTML = `<p class="empty">Add at least one part to see tailored local-flip PC build plans.</p>`;
      return;
    }
    el.innerHTML = builds.map(b => {
      const margin = b.est_local_sale - b.est_remaining_spend;
      return `
        <article class="build-card">
          <div class="build-head">
            <span class="inv-tag accent">${esc(b.tier)}</span>
            <h3>${esc(b.title)}</h3>
            <p class="build-why">${esc(b.why)}</p>
          </div>
          <div class="build-section">
            <h4>From your inventory</h4>
            <ul class="build-owned">${b.owned_used.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
          </div>
          <div class="build-section">
            <h4>Parts to buy</h4>
            <ul class="build-missing">
              ${b.missing_parts.map(m => `<li><span><strong>${esc(m.part)}:</strong> ${esc(m.target)}</span><span class="num">${money(m.budget)}</span></li>`).join("")}
            </ul>
          </div>
          <div class="build-totals">
            <div><span>Est. remaining spend</span><strong class="num">${money(b.est_remaining_spend)}</strong></div>
            <div><span>Target local sale</span><strong class="num">${money(b.est_local_sale)}</strong></div>
            <div><span>Est. gross margin</span><strong class="num good">+${money(margin)}</strong></div>
          </div>
        </article>`;
    }).join("");
  }

  function renderPurchases(purchases, scanLoaded) {
    const el = $("purchases-list");
    if (!scanLoaded) {
      $("purchases-meta").textContent = 'No scan loaded yet · Click "Match against eBay scan"';
      el.innerHTML = `<p class="empty">Run or load an eBay scan to see live listings that pair with your inventory.</p>`;
      return;
    }
    $("purchases-meta").textContent = `${purchases.length} matching listing${purchases.length === 1 ? "" : "s"} found`;
    if (!purchases.length) {
      el.innerHTML = `<p class="empty">No active scanner listings matched your current shelf within strict price bounds.</p>`;
      return;
    }
    el.innerHTML = purchases.map(p => `
      <article class="purchase-card">
        <div class="purchase-top">
          <span class="inv-tag accent">${esc(p.search)}</span>
          <span class="eyebrow">${esc(p.post_date)}</span>
        </div>
        <h3>${p.listing_url ? `<a href="${esc(p.listing_url)}" target="_blank" rel="noopener noreferrer">${esc(p.title)}</a>` : esc(p.title)}</h3>
        <ul class="purchase-reasons">${p.reasons.map(r => `<li>${esc(r)}</li>`).join("")}</ul>
        <div class="purchase-nums">
          <span>Ask: <strong class="num">${money(p.price + p.shipping)}</strong></span>
          <span>Strict value: <strong class="num">${money(p.parts_value)}</strong></span>
          <span>Spread: <strong class="num ${p.profit >= 0 ? "good" : "bad"}">${money(p.profit)}</strong></span>
        </div>
      </article>`).join("");
  }

  let currentItems = [];

  async function loadAll(runScan = false) {
    const res = await fetch("/api/inventory");
    const data = await res.json();
    currentItems = data.items || [];
    renderSummary(data.summary, data.builds);
    renderItems(currentItems);
    renderBuilds(data.builds);

    const recRes = await fetch("/api/inventory/recommendations" + (runScan ? "?scan=1" : ""));
    const rec = await recRes.json();
    renderPurchases(rec.purchases || [], rec.scan_loaded);

    const bldRes = await fetch("/api/builds");
    if (bldRes.ok) {
      const bld = await bldRes.json();
      renderLedger(bld.builds || [], bld.summary || {});
    }
  }

  function renderLedger(builds, summary) {
    $("ledger-meta").textContent = `${summary.sold_count || 0} sold of ${summary.total_builds || 0} builds · ${money(summary.realized_profit || 0)} realized profit`;
    const el = $("ledger-list");
    if (!builds.length) {
      el.innerHTML = `<p class="empty">No builds logged yet. Record your assembled PCs and local cash sales above to track real profit.</p>`;
      return;
    }
    el.innerHTML = builds.map(b => `
      <article class="inv-item" data-build-id="${esc(b.id)}">
        <div class="inv-item-main">
          <div class="inv-item-head">
            <strong>${esc(b.name)}</strong>
            <span class="inv-tag ${b.status === "sold" ? "accent" : ""}">${esc(b.status)}</span>
          </div>
          ${b.parts_summary ? `<p class="inv-notes">${esc(b.parts_summary)}</p>` : ""}
          <div class="inv-badges">
            <span class="inv-tag">Cost: ${money(b.total_cost)}</span>
            ${b.sale_price > 0 ? `<span class="inv-tag">Sale: ${money(b.sale_price)}</span>` : ""}
            ${b.net_profit !== null && b.net_profit !== undefined ? `<span class="inv-tag ${b.net_profit >= 0 ? "accent" : ""}">Net: ${money(b.net_profit)}</span>` : ""}
          </div>
        </div>
        <div class="inv-item-side">
          <div class="inv-item-controls">
            ${b.status !== "sold" ? `<button type="button" class="inv-mini" data-mark-sold="1" title="Mark sold">$</button>` : ""}
            <button type="button" class="inv-mini danger" data-del-build="1" aria-label="Delete build">×</button>
          </div>
        </div>
      </article>`).join("");
  }

  $("ledger-form").addEventListener("submit", async e => {
    e.preventDefault();
    $("ledger-error").textContent = "";
    const res = await fetch("/api/builds", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("bld-name").value.trim(),
        status: $("bld-status").value,
        parts_summary: $("bld-parts").value.trim(),
        parts_cost: Number($("bld-parts-cost").value || 0),
        extra_cost: Number($("bld-extra-cost").value || 0),
        sale_price: Number($("bld-sale-price").value || 0),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      $("ledger-error").textContent = data.error || "Could not log build.";
      return;
    }
    $("ledger-form").reset();
    renderLedger(data.builds, data.summary);
  });

  $("ledger-list").addEventListener("click", async e => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const card = btn.closest("[data-build-id]");
    if (!card) return;
    const id = card.dataset.buildId;
    if (btn.dataset.delBuild) {
      const res = await fetch(`/api/builds/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (res.ok) {
        const data = await res.json();
        renderLedger(data.builds, data.summary);
      }
      return;
    }
    if (btn.dataset.markSold) {
      const priceStr = prompt("Enter local cash sale price (USD):");
      if (priceStr === null) return;
      const sale = Number(priceStr);
      if (!Number.isFinite(sale) || sale <= 0) return;
      const res = await fetch(`/api/builds/${encodeURIComponent(id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: "sold", sale_price: sale }),
      });
      if (res.ok) {
        const data = await res.json();
        renderLedger(data.builds, data.summary);
      }
    }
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
    const res = await fetch("/api/inventory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      $("inv-error").textContent = data.error || "Could not add item.";
      return;
    }
    $("inv-form").reset();
    $("inv-qty").value = "1";
    $("inv-unit-cost").value = "0";
    currentItems = data.items;
    renderSummary(data.summary, data.builds);
    renderItems(currentItems);
    renderBuilds(data.builds);
    $("inv-status").textContent = `Added ${data.item.name}`;
  });

  $("inv-list").addEventListener("click", async e => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const card = btn.closest(".inv-item");
    if (!card) return;
    const id = card.dataset.id;
    const item = currentItems.find(x => x.id === id);
    if (!item) return;

    if (btn.dataset.del) {
      const res = await fetch(`/api/inventory/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (res.ok) {
        const data = await res.json();
        currentItems = data.items;
        renderSummary(data.summary, data.builds);
        renderItems(currentItems);
        renderBuilds(data.builds);
      }
      return;
    }
    const delta = Number(btn.dataset.delta || 0);
    const nextQty = item.quantity + delta;
    if (nextQty < 1) return;
    const res = await fetch(`/api/inventory/${encodeURIComponent(id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ quantity: nextQty }),
    });
    if (res.ok) {
      const data = await res.json();
      currentItems = data.items;
      renderSummary(data.summary, data.builds);
      renderItems(currentItems);
      renderBuilds(data.builds);
    }
  });

  $("match-scan").addEventListener("click", async () => {
    const btn = $("match-scan");
    btn.disabled = true;
    $("inv-status").textContent = "Scanning eBay and matching against your shelf...";
    try {
      await loadAll(true);
      $("inv-status").textContent = "Matched against latest eBay scan";
    } catch {
      $("inv-status").textContent = "Scan match failed. Check eBay API keys.";
    } finally {
      btn.disabled = false;
    }
  });

  loadAll(false);
})();
