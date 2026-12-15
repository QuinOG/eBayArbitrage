document.addEventListener("DOMContentLoaded", function () {
  const $ = id => document.getElementById(id);
  const {esc, money, safeUrl, icon, imageUrl} = window.Parts;
  const {calculate, decision, firstMessage, amount} = window.DealMath;
  const storageKey = "pc-deal-desk-v1";
  const fieldIds = ["kind", "intent", "condition", "listing-url", "listing-title", "listing-text", "price",
    "own-system", "compat-confirmed", "shipping", "repairs", "pickup", "tax-rate", "budget", "target", "tax-shipping",
    "strategy", "whole-resale", "whole-fee", "whole-fixed", "whole-ship", "parts-fee", "parts-fixed", "parts-ship",
    "actual-spent", "actual-recovered", "actual-selling", "inventory-notes", "sales-complete", "seller-reply",
    "seller-price", "seller-firm", "first-draft", "pickup-notes"];
  const value = el => el.type === "checkbox" ? el.checked : el.value;
  const defaults = Object.fromEntries(fieldIds.map(id => [id, value($(id))]));
  let analysis = null, currentId = null, saved = [], comps = [], checks = {}, specifics = [];
  let evidenceKey = "", dirty = false, isDemo = false, requestId = 0;
  const estimates = ["GPU", "CPU", "Motherboard", "RAM", "Storage", "Other parts"];
  $("part-estimates").innerHTML = estimates.map((name, i) => `<div class="estimate-row">
    <label class="field">Part / variant<input id="estimate-name-${i}" value="${name}" maxlength="200"></label>
    <label class="field">Resale, USD<input id="estimate-${i}" type="number" data-money min="0" step="0.01"></label></div>`).join("");

  // Status messages show as a toast. Confirmations fade after a few seconds; problems stay
  // until the next message. The text stays in place for screen readers and tests.
  let statusTimer, importedImage = "";
  const LASTING = /could not|blocked|failed|damaged|cannot|older extraction|enter a valid|changed listing|identities changed/i;
  function status(text) {
    const el = $("desk-status");
    el.textContent = text;
    el.classList.toggle("is-shown", !!text);
    clearTimeout(statusTimer);
    if (text && !LASTING.test(text)) statusTimer = setTimeout(() => el.classList.remove("is-shown"), 6000);
  }
  let recoveryRaw = null, recoveryNeeded = false, recoveryKey = null;
  try {
    recoveryRaw = localStorage.getItem(storageKey);
    const parsed = JSON.parse(recoveryRaw || "[]");
    if (!Array.isArray(parsed)) throw new Error("Invalid saved deals");
    saved = parsed.filter(d => d && typeof d.id === "string" && d.fields && Array.isArray(d.analysis?.parts) && Array.isArray(d.analysis.checklist));
    recoveryNeeded = saved.length !== parsed.length;
    if (recoveryNeeded) status("Some saved deals could not be read. Their original data will be preserved before saving.");
  } catch (e) { recoveryNeeded = true; status("Saved deals could not be read. Browser storage may be blocked or damaged. Existing storage has not been changed."); }
  function fingerprint() {
    return JSON.stringify(["kind", "listing-title", "listing-text", "listing-url", "condition"].map(id => $(id).value));
  }
  function readFields() { return Object.fromEntries(fieldIds.map(id => [id, value($(id))])); }
  function mathFields() {
    return {price: $("price").value, shipping: $("shipping").value, repairs: $("repairs").value, pickup: $("pickup").value,
      tax_rate: $("tax-rate").value, tax_shipping: $("tax-shipping").checked, budget: $("budget").value,
      target: $("target").value, intent: $("intent").value, strategy: $("strategy").value,
      whole_resale: $("whole-resale").value, whole_fee: $("whole-fee").value, whole_fixed: $("whole-fixed").value,
      whole_ship: $("whole-ship").value, parts_fee: $("parts-fee").value, parts_fixed: $("parts-fixed").value,
      parts_ship: $("parts-ship").value, part_values: estimates.map((_, i) => $("estimate-" + i).value)};
  }
  function chooseTab(name, focus = false) {
    document.querySelectorAll("[data-tab]").forEach(b => {
      const active = b.dataset.tab === name;
      b.setAttribute("aria-selected", String(active)); b.tabIndex = active ? 0 : -1;
      $("panel-" + b.dataset.tab).hidden = !active;
      if (active && focus) b.focus();
    });
  }
  document.querySelectorAll("[data-tab]").forEach((b, i, tabs) => {
    b.addEventListener("click", () => chooseTab(b.dataset.tab));
    b.addEventListener("keydown", e => {
      let index = i;
      if (e.key === "ArrowRight") index = (i + 1) % tabs.length;
      else if (e.key === "ArrowLeft") index = (i + tabs.length - 1) % tabs.length;
      else if (e.key === "Home") index = 0;
      else if (e.key === "End") index = tabs.length - 1;
      else return;
      e.preventDefault(); chooseTab(tabs[index].dataset.tab, true);
    });
  });
  function snapshot() {
    return {id: currentId || crypto.randomUUID(), fields: readFields(), analysis, comps, checks, specifics,
      evidenceKey, isDemo, estimates: estimates.map((_, i) => ({name: $("estimate-name-" + i).value, value: $("estimate-" + i).value})),
      updated: new Date().toISOString()};
  }
  function save(explicit = false) {
    if (!analysis || (fingerprint() !== evidenceKey && explicit)) {
      if (explicit) status("Review the changed listing evidence before saving.");
      return;
    }
    if (!explicit && !currentId) return;
    const row = snapshot();
    const next = [row, ...saved.filter(d => d.id !== row.id)];
    try {
      if (recoveryNeeded) {
        const original = recoveryRaw ?? localStorage.getItem(storageKey);
        if (original) {
          recoveryKey ||= storageKey + "-recovery-" + crypto.randomUUID();
          localStorage.setItem(recoveryKey, original);
        }
      }
      localStorage.setItem(storageKey, JSON.stringify(next));
      recoveryNeeded = false;
      saved = next; currentId = row.id; dirty = false;
      $("capture-label").textContent = "Saved in this browser";
      $("save-deal").textContent = "Save deal";
      if (explicit) status("Deal saved in this browser, including your notes and private costs." + (recoveryKey ? " Unreadable prior data is preserved in a browser recovery copy." : ""));
      renderSaved();
    } catch (e) { status("Could not save. Browser storage is full or blocked. Keep this tab open to retain your edits."); }
  }
  function renderSaved() {
    const query = $("saved-search").value.toLowerCase();
    const filter = $("saved-filter").value;
    const rows = saved.filter(d => (filter === "all" || d.fields.intent === filter) && String(d.fields["listing-title"]).toLowerCase().includes(query));
    $("saved-list").innerHTML = rows.length ? rows.map(d => `<div class="saved-card">
      <button type="button" data-load="${esc(d.id)}" aria-current="${d.id === currentId}">${esc(d.fields["listing-title"])}
      <small>${d.isDemo ? "Demo · " : ""}${d.fields.intent === "flip" ? "Flip" : "Upgrade"} · ${esc(new Date(d.updated).toLocaleDateString())}</small></button>
      <button type="button" class="saved-delete" data-delete="${esc(d.id)}">Remove saved deal</button></div>`).join("") :
      `<p class="saved-empty">${saved.length ? "No saved deals match." : "Saved deals will appear here in this browser."}</p>`;
  }
  function restore(d) {
    requestId++;
    analysis = d.analysis; currentId = d.id; comps = d.comps || []; checks = d.checks || {}; specifics = d.specifics || [];
    const oldAnalysis = d.analysis.evidence_version !== 2;
    evidenceKey = oldAnalysis ? "" : d.evidenceKey; isDemo = d.isDemo; dirty = false;
    for (const id of fieldIds) { const el = $(id); if (el.type === "checkbox") el.checked = !!d.fields[id]; else el.value = d.fields[id] ?? defaults[id]; }
    estimates.forEach((name, i) => { $("estimate-name-" + i).value = d.estimates?.[i]?.name || name; $("estimate-" + i).value = d.estimates?.[i]?.value ?? ""; });
    renderAnalysis(false); renderSaved(); chooseTab("evidence"); status(oldAnalysis ? "This saved analysis uses older extraction rules. Review listing evidence again before using its offer or drafts. Your costs and notes were preserved." : "Opened saved deal. Seller claims and your pickup checks remain separate.");
  }
  function reset() { importedImage = "";
    requestId++; analysis = null; currentId = null; comps = []; checks = {}; specifics = []; evidenceKey = ""; dirty = false; isDemo = false;
    fieldIds.forEach(id => { const el = $(id); if (el.type === "checkbox") el.checked = defaults[id]; else el.value = defaults[id]; });
    estimates.forEach((name, i) => { $("estimate-name-" + i).value = name; $("estimate-" + i).value = ""; });
    $("ebay-link").value = ""; $("workspace").hidden = true; $("capture-label").textContent = "New deal"; $("intake-error").textContent = "";
    $("toggle-intake").hidden = true; document.querySelector(".intake").classList.remove("intake--collapsed"); status(""); renderSaved();
  }
  $("new-deal").addEventListener("click", () => {
    if (dirty && !confirm("Discard this unsaved deal?")) return;
    reset(); $("listing-title").focus();
  });
  $("saved-list").addEventListener("click", e => {
    const load = e.target.closest("[data-load]");
    if (load) {
      if (dirty && !confirm("Discard unsaved edits and open this deal?")) return;
      restore(saved.find(d => d.id === load.dataset.load));
    }
    const remove = e.target.closest("[data-delete]");
    if (remove && confirm("Remove this saved deal from this browser?")) {
      const next = saved.filter(d => d.id !== remove.dataset.delete);
      try { localStorage.setItem(storageKey, JSON.stringify(next)); saved = next;
        if (currentId === remove.dataset.delete) { currentId = null; dirty = true; if (analysis) $("capture-label").textContent = "Evidence reviewed"; }
        renderSaved(); status("Saved deal removed. The marketplace listing was not changed."); }
      catch (error) { status("Could not remove the saved deal. Browser storage is blocked."); }
    }
  });
  ["saved-search", "saved-filter"].forEach(id => $(id).addEventListener("input", renderSaved));

  async function review(body, button) {
    const ticket = ++requestId, original = button.textContent, requestedEvidence = fingerprint();
    button.disabled = true; button.textContent = "Reading evidence…"; $("intake-error").textContent = "";
    try {
      let response;
      try { response = await fetch("/api/desk/analyze", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)}); }
      catch (error) { throw new Error("Could not reach the app. Check that it is running, then try again."); }
      const data = await response.json().catch(() => ({}));
      if (ticket !== requestId) return;
      if (!response.ok) throw new Error(data.error || "Could not review the listing.");
      const changedParts = analysis && JSON.stringify(analysis.parts.map(p => p.model)) !== JSON.stringify(data.parts.map(p => p.model));
      if (importedImage && data.listing && !data.listing.image_url) data.listing.image_url = importedImage;
      analysis = data;
      if (changedParts) {
        $("whole-resale").value = "";
        estimates.forEach((_, i) => $("estimate-" + i).value = "");
      }
      if (body.link) {
        const d = data.listing;
        $("listing-title").value = d.title; $("listing-text").value = (d.description || []).join("\n");
        $("listing-url").value = d.listing_url || ""; $("condition").value = d.condition || "Not stated";
        $("price").value = d.price; $("shipping").value = data.shipping_unknown ? "" : d.shipping;
        specifics = d.specifics || [];
      }
      evidenceKey = body.link ? fingerprint() : requestedEvidence; checks = {}; $("compat-confirmed").checked = false;
      renderAnalysis(true); chooseTab("evidence"); dirty = true; save();
      status(changedParts ? "Part identities changed. Resale estimates were cleared so the old hardware cannot carry a new valuation." : isDemo ? "Demo inputs loaded. These are fictional prices and seller replies, not a live listing." : "Evidence reviewed. Check the unknowns, then enter your costs and price limit.");
    } catch (e) { if (ticket === requestId) $("intake-error").textContent = e.message || "Could not reach the app."; }
    finally { button.disabled = false; button.textContent = original; }
  }
  $("intake-form").addEventListener("submit", e => {
    e.preventDefault();
    review({kind:$("kind").value, title:$("listing-title").value, description:$("listing-text").value,
      price:$("price").value, shipping:$("shipping").value, listing_url:$("listing-url").value,
      condition:$("condition").value, specifics}, e.submitter);
  });
  $("ebay-form").addEventListener("submit", e => {
    e.preventDefault();
    if (dirty && (analysis || $("listing-title").value || $("listing-text").value) && !confirm("Replace this unsaved deal with an eBay listing?")) return;
    const link = $("ebay-link").value, kind = $("kind").value; reset(); $("ebay-link").value = link; $("kind").value = kind;
    review({link, kind:$("kind").value}, e.submitter);
  });
  function renderAnalysis(fresh) {
    $("workspace").hidden = false;
    $("capture-label").textContent = currentId ? "Saved in this browser" : "Evidence reviewed";
    $("toggle-intake").hidden = false; $("toggle-intake").setAttribute("aria-expanded", "false");
    document.querySelector(".intake").classList.add("intake--collapsed");
    $("deal-title").textContent = analysis.listing.title;
    const thumb = imageUrl(analysis.listing.image_url, 300);
    $("deal-thumb").innerHTML = thumb ? `<img src="${thumb}" alt="" referrerpolicy="no-referrer">` : icon($("kind").value === "gpu" ? "gpu" : "pc");
    $("deal-source").textContent = `${isDemo ? "Demo inputs" : analysis.listing.listing_url?.includes("ebay.") ? "eBay listing" : "Pasted listing"} · ${analysis.listing.condition || "Condition not stated"} · Captured ${new Date(analysis.captured_at).toLocaleString()}`;
    $("part-evidence").innerHTML = analysis.parts.map(p => `<div class="part-fact"><span>${esc(p.name)}</span><div>
      <strong>${esc(p.model || "Unknown")}</strong><small class="${p.status === "stated" ? "stated" : ""}">${esc(p.status)} · Unverified</small>
      ${p.evidence.length ? `<details><summary>Read source text</summary>${p.evidence.map(ev => `<blockquote>${esc(ev.text)}<br><span>From ${esc(ev.source)}</span></blockquote>`).join("")}</details>` : ""}</div></div>`).join("") +
      (analysis.shipping_unknown ? '<p class="desk-warning">eBay did not return a shipping cost. Enter it before calculating an offer.</p>' : "");
    $("reference-note").textContent = analysis.reference_note;
    const lf = analysis.listing?.local_flip;
    const lfBox = $("desk-local-flip");
    if (lfBox) {
      if (lf && lf.applicable) {
        const maxItem = lf.max_item_price ?? lf.max_buy_price;
        const missingHtml = (lf.missing_for_build || []).length
          ? `<ul class="desk-list" style="margin-top:8px;">${lf.missing_for_build.map(m => `<li>${esc(m.label)}: ${money(m.est_cost)}</li>`).join("")}</ul>`
          : `<p class="section-note" style="margin-top:6px;">No missing build parts budgeted.</p>`;
        lfBox.innerHTML = `<div class="bento-card" style="margin:14px 0;padding:12px 14px;">
          <div class="section-head subhead"><h4>Local PC flip estimate (${esc(lf.target_platform || "PC")} + ${esc(lf.target_gpu || "GPU")})</h4><span class="tag-outline">${lf.sale_source === "calibrated" ? `Calibrated (${lf.real_sales_count} sales)` : "Static baseline"}</span></div>
          <p class="section-note">Est. local sale <strong>${money(lf.est_local_sale)}</strong> · Completion ${money(lf.completion_cost)} · Total build ${money(lf.total_build_cost)} · Net <strong>${(lf.local_profit >= 0 ? "+" : "") + money(lf.local_profit)}</strong> (${lf.local_roi_pct}% ROI)</p>
          <p class="section-note"><strong>Max BIN (item):</strong> ${money(maxItem)} · <strong>Suggested offer:</strong> ${money(lf.max_offer_price)} · <strong>Headroom:</strong> ${(lf.headroom >= 0 ? "+" : "") + money(lf.headroom)}</p>
          ${missingHtml}
        </div>`;
      } else {
        lfBox.innerHTML = "";
      }
    }
    $("references").innerHTML = analysis.parts.filter(p => p.reference).map(p => `<div class="reference-row"><strong>${esc(p.model)} · ${money(p.reference.value)}</strong><span>${p.reference.sales} sales · ${esc(p.reference.kind)} · date unknown · ${esc(p.reference.confidence)} data confidence</span></div>`).join("") || "No legacy references for the identified parts.";
    $("questions").innerHTML = analysis.questions.map(q => `<li>${esc(q)}</li>`).join("");
    $("compatibility").innerHTML = analysis.compatibility.map(q => `<li>${esc(q)}</li>`).join("");
    $("pickup-checklist").innerHTML = analysis.checklist.map(item => `<label class="check-line"><input type="checkbox" data-check="${esc(item.id)}" ${checks[item.id] ? "checked" : ""}><span>${esc(item.text)}</span></label>`).join("");
    if (fresh) {
      $("first-draft").value = firstMessage(analysis);
      estimates.forEach((name, i) => {
        const p = analysis.parts.find(p => p.name === name);
        $("estimate-name-" + i).value = p?.model || name;
      });
    }
    renderComps(); update();
  }
  const showMoney = n => n == null ? "Not entered" : money(n);
  function update() {
    if (!analysis) return;
    const stale = fingerprint() !== evidenceKey;
    $("stale-warning").hidden = !stale;
    const flip = $("intent").value === "flip";
    $("flip-fields").hidden = !flip; $("profit-total").hidden = !flip; $("actual-fields").hidden = !flip;
    document.querySelectorAll(".listing-action").forEach(a => {
      const raw = $("listing-url").value;
      const url = safeUrl(raw);
      if (url === "#") { a.removeAttribute("href"); a.textContent = "Add listing link above"; a.setAttribute("aria-disabled", "true"); }
      else { a.href = raw; a.textContent = "Open listing"; a.removeAttribute("aria-disabled"); }
    });
    const checked = Object.values(checks).filter(Boolean).length;
    $("verified-count").textContent = `${checked}/${analysis.checklist.length} personally checked`;
    $("decision-checks").textContent = `${checked} of ${analysis.checklist.length}`;
    $("decision-checks").classList.toggle("is-done", checked === analysis.checklist.length && checked > 0);
    const asking = $("price").value;
    $("deal-price").textContent = asking === "" ? "No price" : money(Number(asking));
    $("compat-status").textContent = $("compat-confirmed").checked ? "You marked compatibility checked. Pickup condition is still separate." : "Compatibility remains unverified. Check the maker specifications against your PC.";
    $("money-error").textContent = "";
    document.querySelectorAll("[data-copy]").forEach(b => b.disabled = stale);
    try {
      const c = calculate(mathFields());
      const next = decision(c, analysis, $("seller-reply").value, $("seller-price").value, $("seller-firm").checked);
      $("next-action").textContent = stale ? "Review changed evidence" : next.action;
      $("decision-reason").textContent = stale ? "Recheck the listing before using a price limit or message." : next.reason;
      $("all-in").textContent = money(c.allIn);
      const maxOfferEl = $("max-offer");
      maxOfferEl.textContent = stale ? "Review needed" : c.ceiling == null ? "Set a limit" : c.ceiling < 0 ? "No viable offer" : money(c.ceiling);
      maxOfferEl.classList.toggle("has-ceiling", !stale && c.ceiling != null && c.ceiling >= 0);
      $("projected-profit").textContent = showMoney(c.chosen.profit);
      $("next-draft").value = stale ? "Review the listing evidence again before drafting a reply." : next.draft;
      const base = `<p>At asking: ${money(c.price)} price + ${money(c.shipping)} shipping + ${money(c.tax)} tax + ${money(c.repairs)} repairs + ${money(c.pickup)} pickup = ${money(c.allIn)}.</p>`;
      const budget = c.affordable == null ? "No separate all-in budget entered." : `Budget ceiling = (${money(c.budget)} budget − ${money(c.fixed)} fixed acquisition costs) ÷ ${(1+c.taxRate).toFixed(4)} = ${money(c.affordable)} listing price.`;
      $("ceiling-math").innerHTML = base + (flip ? `<p>${c.chosen.net == null ? "Enter resale estimates for the selected strategy." : `Flip ceiling = (${money(c.chosen.net)} net resale − ${money(c.target)} target profit − ${money(c.fixed)} fixed acquisition costs) ÷ ${(1+c.taxRate).toFixed(4)} = ${money(c.chosen.ceiling)}.`}</p>` : "") + `<p>${budget}</p><p>${flip ? "Use the lower of the flip and budget ceilings when both exist. " : ""}Amounts round down to cents. Tax applies to price${$("tax-shipping").checked ? " and shipping" : ""}. Repair and pickup taxes, if any, belong in those costs.</p>`;
      if (flip && analysis.unknowns.length) $("ceiling-math").insertAdjacentHTML("beforeend", '<p class="desk-warning">Conditional ceiling. The parts and resale estimates still need evidence.</p>');
      $("exit-comparison").innerHTML = `<table><caption>Projected exit comparison at asking price</caption><thead><tr><th scope="col">USD</th><th scope="col">Whole</th><th scope="col">Part out</th></tr></thead><tbody>` +
        [["Gross proceeds","gross"],["Selling fees","fees"],["Outbound shipping","shipping"],["Net proceeds","net"],["Projected profit","profit"],["Max listing price for target","ceiling"]].map(([label,key]) => `<tr><th scope="row">${label}</th><td>${showMoney(c.whole[key])}</td><td>${showMoney(c.parts[key])}</td></tr>`).join("") + `</tbody></table><p class="section-note">${c.omittedParts} blank part estimates omitted. Part-out proceeds assume each entered part sells. Compare cash by the same date. For example, a whole PC nets $250 by Friday. Selling the GPU for $180 with $10 shipping nets $170 by Friday. Enter $0 for unsold parts in that scenario. If they later sell for $100 with $15 shipping, total proceeds reach $255.</p>`;
    } catch (e) {
      $("money-error").textContent = e.message; $("next-action").textContent = "Complete the costs";
      $("decision-reason").textContent = "A missing or invalid amount cannot produce an offer.";
      ["all-in", "max-offer", "projected-profit"].forEach(id => $(id).textContent = "—");
      $("max-offer").classList.remove("has-ceiling");
      $("next-draft").value = "Complete the costs before drafting a reply.";
      $("ceiling-math").textContent = "Enter valid costs to see the calculation.";
      $("exit-comparison").textContent = "Complete the costs to compare exits.";
      document.querySelector('[data-copy="next-draft"]').disabled = true;
    }
    const actualIds = ["actual-spent", "actual-recovered", "actual-selling"];
    try {
      const actual = actualIds.map(id => amount($(id).value, id.replaceAll("-", " "), true));
      if (actual.some(v => v == null)) $("actual-result").textContent = "Enter all three actual cash amounts to see cash position. Forecasts are never counted as recovered cash.";
      else {
        const [spent, recovered, selling] = actual;
        const label = $("sales-complete").checked ? "Realized profit after all sales and costs" : "Cash position to date; inventory remains separate";
        $("actual-result").textContent = `${label}: ${money(recovered)} recovered − ${money(selling)} selling costs − ${money(spent)} acquisition = ${money(recovered-selling-spent)}.`;
      }
    } catch(e) { $("actual-result").textContent = e.message; }
  }
  function renderComps() {
    $("comps").innerHTML = comps.map((c, i) => `<div class="comp-item"><a href="${safeUrl(c.url)}" target="_blank" rel="noopener noreferrer">${esc(c.model)}</a> · ${money(c.price)}<small>${esc(c.type === "sold" ? "User-reported sold" : "Asking price")} · ${esc(c.date)} · ${esc(c.condition)} · recorded ${esc(c.recorded.slice(0,10))}</small><button type="button" data-remove-comp="${i}">Remove reference</button></div>`).join("");
  }
  $("comp-form").addEventListener("submit", e => {
    e.preventDefault(); $("comp-error").textContent = "";
    try {
      const url = new URL($("comp-url").value);
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error("Use an http or https source URL.");
      const date = $("comp-date").value;
      if (!date || date > new Date().toISOString().slice(0,10)) throw new Error("Comp date must be today or earlier.");
      comps.push({model:$("comp-model").value.trim(), url:url.href, date, condition:$("comp-condition").value.trim(),
        type:$("comp-type").value, price:amount($("comp-price").value,"comp price"), recorded:new Date().toISOString()});
      $("comp-form").reset(); renderComps(); dirty = true; save();
    } catch(e) { $("comp-error").textContent = e.message; }
  });
  $("comps").addEventListener("click", e => { const b = e.target.closest("[data-remove-comp]"); if (b) { comps.splice(Number(b.dataset.removeComp),1); renderComps(); dirty = true; save(); } });
  $("pickup-checklist").addEventListener("change", e => { if (e.target.dataset.check) { checks[e.target.dataset.check] = e.target.checked; update(); dirty = true; save(); } });
  $("save-deal").addEventListener("click", () => save(true));
  if ($("desk-bought")) {
    $("desk-bought").addEventListener("click", async () => {
      if (!analysis) return;
      const c = calculate(mathFields());
      const defaultPaid = (c.allIn || Number($("price").value || 0)).toFixed(2);
      const entered = window.prompt(`Actual landed cost paid (USD) for "${analysis.listing.title.slice(0, 60)}":`, defaultPaid);
      if (entered === null) return;
      const landedCost = Number(entered);
      if (!Number.isFinite(landedCost) || landedCost < 0) {
        status("Enter a valid cost of 0 or more.");
        return;
      }
      const btn = $("desk-bought");
      btn.disabled = true;
      try {
        const res = await fetch("/api/triage/bought", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            item_id: analysis.listing.item_id || analysis.listing.listing_url || `desk-${Date.now()}`,
            title: analysis.listing.title,
            price: Number($("price").value || 0),
            landed_cost: landedCost,
            parts: analysis.listing.parts || [],
            extras: analysis.listing.extras || [],
          }),
        });
        const out = await res.json();
        if (!res.ok) {
          status(out.error || "Could not move purchase into inventory.");
          return;
        }
        status(`Moved ${(out.added_inventory_ids || []).length} part(s) into Inventory (${money(landedCost)}).`);
      } catch {
        status("Could not reach the app to add parts to inventory.");
      } finally {
        btn.disabled = false;
      }
    });
  }
  $("toggle-intake").addEventListener("click", () => {
    const collapsed = document.querySelector(".intake").classList.toggle("intake--collapsed");
    $("toggle-intake").setAttribute("aria-expanded", String(!collapsed));
  });
  $("suggest-reply").addEventListener("click", () => { update(); status("Reply updated from your costs, the confirmed counter price, and missing evidence. Review it before copying."); });
  document.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($(b.dataset.copy).value); status("Draft copied. Open the listing, review it, and send it yourself."); }
    catch(e) { $(b.dataset.copy).focus(); $(b.dataset.copy).select(); status("Clipboard access failed. The draft is selected so you can copy it manually."); }
  }));
  $("desk-main").addEventListener("input", e => {
    if (!e.target.matches("input,textarea,select") || e.target.closest("#comp-form") || e.target.id === "ebay-link") return;
    dirty = true; update(); save();
  });
  window.addEventListener("beforeunload", e => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
  document.querySelectorAll("[data-demo]").forEach(b => b.addEventListener("click", async () => {
    if (dirty && !confirm("Replace unsaved edits with demo inputs?")) return;
    reset(); isDemo = true; $("condition").value = "Used, seller-stated";
    const gpu = b.dataset.demo === "gpu";
    const fields = gpu ? {kind:"gpu", intent:"upgrade", "listing-title":"MSI RTX 3060 12GB used graphics card", "listing-text":"MSI RTX 3060 12GB. Seller says it works; no test video or repair history provided.", price:"200", budget:"200", pickup:"10", "seller-reply":"I can do $230. Not firm, open to an offer.", "seller-price":"230", "tax-rate":"0"} :
      {kind:"pc", intent:"flip", "listing-title":"Gaming PC, i7 + RTX", "listing-text":"Gaming PC with i7 and RTX graphics. Runs all games. No exact models or test evidence provided.", price:"400", budget:"450", target:"100", pickup:"20", repairs:"30", "tax-rate":"0", "whole-resale":"650", "whole-fee":"10", "whole-fixed":"5", "whole-ship":"40", "parts-fee":"10", "parts-fixed":"6", "parts-ship":"50", "seller-reply":"Still available. Which specs do you need?"};
    Object.entries(fields).forEach(([id,v]) => $(id).value = v);
    if (!gpu) ["230","100","70","40","40","20"].forEach((v,i) => $("estimate-" + i).value = v);
    await review({kind:$("kind").value, title:$("listing-title").value, description:$("listing-text").value,
      price:$("price").value, shipping:0, condition:"Used, seller-stated"}, b);
  }));
  renderSaved();
  let imported = null;
  try { imported = sessionStorage.getItem("pc-deal-desk-import"); }
  catch(e) { status("Browser storage is blocked. Paste a listing above to review it without saving."); }
  if (imported) {
    sessionStorage.removeItem("pc-deal-desk-import");
    try {
      const d = JSON.parse(imported);
      importedImage = d.image_url || "";
      $("kind").value = d.search === "GPU" ? "gpu" : "pc";
      $("listing-title").value = d.title; $("listing-url").value = d.listing_url || "";
      $("listing-text").value = (d.description || []).join("\n"); $("price").value = d.price;
      const shipping = d.shipping_unknown || d.shipping == null ? "" : d.shipping;
      $("shipping").value = shipping; specifics = d.specifics || []; $("condition").value = d.condition || "Not stated";
      review({kind:$("kind").value, title:d.title, listing_url:d.listing_url, description:$("listing-text").value,
        price:d.price, shipping, specifics, condition:d.condition}, $("intake-form").querySelector("button"));
    } catch(e) { status("Could not import the scanner listing. Paste its details above."); }
  }
});
