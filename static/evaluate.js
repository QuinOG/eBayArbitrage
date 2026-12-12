// "Evaluate a listing" page.
// The server finds the parts and their values. After that, everything here is
// recalculated in the browser as you edit values, add parts, or change the price.

document.addEventListener("DOMContentLoaded", function () {
  const { esc, safeUrl, money, spread, stamp, icon, empty, imageUrl } = window.Parts;
  const evalEmpty = document.getElementById("eval-empty");
  const EMPTY_HTML = '<div class="eval-start"><div><h2>What is it worth?</h2><p>Check the parts, estimate the total cost and set an offer limit before contacting the seller.</p></div><i class="gpu-art" aria-hidden="true"></i></div>';
  evalEmpty.innerHTML = EMPTY_HTML;
  let current = null;

  // While the server prices a listing: the two-column layout drawn as placeholders.
  function showLoading() {
    result.style.display = "none";
    bench.hidden = true;
    evalEmpty.hidden = false;
    evalEmpty.innerHTML = `<div class="eval-skeleton" aria-busy="true" aria-label="Pricing parts">
      <div class="sk-col">
        <span class="skeleton sk-line" style="width:30%"></span>
        <span class="skeleton" style="height:22px;width:80%"></span>
        ${Array.from({ length: 4 }, () => '<span class="skeleton" style="height:40px;width:100%;margin-top:8px"></span>').join("")}
      </div>
      <div class="sk-col">
        <span class="skeleton" style="height:28px;width:40%"></span>
        <span class="skeleton" style="height:40px;width:60%;margin-top:12px"></span>
        <span class="skeleton" style="height:120px;width:100%;margin-top:16px"></span>
      </div>
    </div>`;
  }

  // Hand the evaluated listing to the deal desk, the same way the scanner does.
  function sendToDesk() {
    if (!current) return;
    const gpuOnly = current.parts.length === 1 && current.parts[0].name === "GPU";
    const listing = {
      ...current,
      search: gpuOnly ? "GPU" : "Combo",
      title: titleBox.value.trim() || current.title,
      price: num(result.querySelector("#r_price")),
      shipping: num(result.querySelector("#r_shipping")),
    };
    try {
      sessionStorage.setItem("pc-deal-desk-import", JSON.stringify(listing));
      location.href = "/";
    } catch {
      errorBox.textContent = "Browser storage is blocked. Open the deal desk and paste the listing there.";
    }
  }
  const linkForm = document.getElementById("link_form");
  const manualForm = document.getElementById("manual_form");
  const titleBox = document.getElementById("title");
  const descriptionBox = document.getElementById("description");
  const priceBox = document.getElementById("price");
  const shippingBox = document.getElementById("shipping");
  const errorBox = document.getElementById("error");
  const result = document.getElementById("result");
  const bench = document.getElementById("bench");

  const loadedNote = document.getElementById("loaded_note");

  let taxRate = 0;
  let taxOnShipping = true;
  let lowConfidence = false;
  // The item specifics, link and condition of the listing loaded from eBay. The form only
  // holds the title and description, so these are sent again when you press Evaluate.
  let loaded = null;

  function setLoaded(listing) {
    loaded = listing ? { specifics: listing.specifics || [], listing_url: listing.listing_url,
                         condition: listing.condition } : null;
    const count = loaded ? loaded.specifics.length : 0;
    loadedNote.hidden = !count;
    loadedNote.querySelector("span").textContent =
      `Also uses the ${count} item specifics from the loaded listing.`;
  }

  function num(input) {
    const n = parseFloat(input.value);
    return isNaN(n) ? 0 : n;
  }

  async function evaluate(body, button) {
    errorBox.textContent = "";
    const label = button.textContent;
    button.disabled = true;
    button.textContent = body.link ? "Loading" : "Evaluating";
    showLoading();
    try {
      const response = await fetch("/api/evaluate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok) {
        errorBox.textContent = data.error;
        result.style.display = "none";
        bench.hidden = true;
        evalEmpty.innerHTML = EMPTY_HTML;
        return;
      }
      taxRate = data.sales_tax_rate;
      taxOnShipping = data.tax_on_shipping;
      const d = data.listing;
      if (body.link) setLoaded(d);
      // Copy the listing into the form, so you can edit the title and evaluate again.
      titleBox.value = d.title;
      descriptionBox.value = (d.description || []).join("\n");
      priceBox.value = d.price.toFixed(2);
      shippingBox.value = d.shipping.toFixed(2);
      showResult(d, data.min_profit);
    } catch (err) {
      console.error(err);
      errorBox.textContent = "Something went wrong. Check the terminal running app.py.";
      evalEmpty.innerHTML = EMPTY_HTML;
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }

  function partRow(name, model, detail, value, low) {
    return `
      <tr class="part-row ${low ? "low-row" : ""}">
        <td>${esc(name)}</td>
        <td>${model}<div class="part-data"><span class="dot ${low ? "low" : "high"}"></span>${esc(detail)}</div></td>
        <td class="num"><input class="value" type="number" step="0.01" value="${value.toFixed(2)}"></td>
        <td><button type="button" class="remove" title="Remove this part" aria-label="Remove this part">×</button></td>
      </tr>`;
  }

  // Detail line under a priced part: sales, confidence, how it was priced, and where it was found.
  function partDetail(p) {
    const how = p.kind === "fallback" ? `fallback: ${p.priced_as}` : p.kind;
    const base = p.kind === "no data" ? "no price data, type a value" : `${p.sales} sales · ${p.confidence} · ${how}`;
    return p.source && p.source !== "title" ? `${base} · from ${p.source}` : base;
  }

  // Part types for the "Add part" row. The first four are priced from data/prices.csv.
  const PRICED = { cpu: "CPU", mobo: "Motherboard", ram: "RAM", gpu: "GPU" };
  const OTHER = ["Cooler", "PSU", "Storage", "Case", "Other"];

  function addPartRow() {
    const options = Object.entries(PRICED).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")
      + OTHER.map(n => `<option value="">${n}</option>`).join("");
    return `
      <tr class="part-row added">
        <td><select class="part-type">${options}</select></td>
        <td><input class="part-name" type="text" placeholder="Model, e.g. RTX 3060 12GB">
            <div class="part-data"><span class="dot high"></span><span class="lookup">type a model and press Enter</span></div></td>
        <td class="num"><input class="value" type="number" step="0.01" value="0.00"></td>
        <td><button type="button" class="remove" title="Remove this part" aria-label="Remove this part">×</button></td>
      </tr>`;
  }

  // Look up a typed CPU, board, RAM or GPU in prices.csv and fill in its value.
  async function lookupRow(row) {
    const part = row.querySelector(".part-type").value;
    const text = row.querySelector(".part-name").value.trim();
    const note = row.querySelector(".lookup");
    // Each call takes a new number, so an older answer that arrives late is ignored.
    const ticket = (row._ticket || 0) + 1;
    row._ticket = ticket;
    if (!part) {
      note.textContent = "no price data for this type, type a value";
      return;
    }
    if (!text) {
      row.querySelector(".value").value = "0.00";
      recalc();
      return;
    }
    note.textContent = "looking up...";
    let response, p;
    try {
      response = await fetch("/api/price", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ part, text }),
      });
      if (row._ticket !== ticket) return;
      p = await response.json();
      if (row._ticket !== ticket) return;
    } catch (err) {
      if (row._ticket !== ticket) return;
      console.error(err);
      note.textContent = "lookup failed, type a value";
      row.classList.add("low-row");
      row.querySelector(".dot").className = "dot low";
      row.querySelector(".value").value = "0.00";
      recalc();
      return;
    }
    const low = !response.ok || p.confidence !== "high";
    row.classList.toggle("low-row", low);
    row.querySelector(".dot").className = "dot " + (low ? "low" : "high");
    if (!response.ok) {
      note.textContent = p.error;
      row.querySelector(".value").value = "0.00";
      recalc();
      return;
    }
    note.textContent = `${p.model} · ${partDetail(p)}`;
    row.querySelector(".value").value = p.value.toFixed(2);
    recalc();
  }

  function showResult(d, minProfit) {
    const rows = d.parts.map(p => partRow(p.name, esc(p.model), partDetail(p), p.value, p.confidence !== "high"));
    d.missing.forEach(m => rows.push(partRow(m.name, '<span class="unknown">not identified</span>', "type a value, or remove", 0, true)));
    (d.extras || []).forEach(e => rows.push(partRow(e.name, esc(e.model),
      `no price data, type a value${e.source !== "title" ? " · from " + e.source : ""}`, 0, true)));

    const link = d.listing_url
      ? `<a href="${safeUrl(d.listing_url)}" target="_blank" rel="noopener">${esc(d.title)}</a>`
      : esc(d.title);
    const flags = d.flags.length
      ? `<section class="eval-section"><h3>Missing or risky details</h3><ul class="flags">${d.flags.map(f => `<li>${esc(f)}</li>`).join("")}</ul></section>`
      : "";
    const photo = imageUrl(d.image_url, 300);
    lowConfidence = d.confidence === "low";
    current = d;

    // Park the bench outside the result before it is redrawn, then move it into the left column.
    result.parentNode.appendChild(bench);
    result.innerHTML = `
      <div class="eval-main">
        <div class="r-head">
          <span class="r-photo">${photo ? `<img src="${photo}" alt="" referrerpolicy="no-referrer">` : icon("pc")}</span>
          <div>
            <p class="r-meta">${esc(d.condition || "Entered by hand")}${d.listing_url ? " · eBay listing" : ""}</p>
            <h2>${link}</h2>
          </div>
        </div>
        <section class="eval-section">
          <div class="eval-section-head"><h3>Identified components</h3><span class="hint">Edit any value. Totals update as you type.</span></div>
          <table class="parts">
            <tbody id="part_rows">${rows.join("")}</tbody>
            <tr><td colspan="4"><button type="button" id="add_part">Add part</button></td></tr>
          </table>
        </section>
        ${flags}
      </div>
      <aside class="eval-side" aria-label="Verdict">
        ${"deal_decision" in d && window.DealView ? window.DealView.decisionCard(d.deal_decision) : ""}
        <div class="verdict-card">
          <div id="stamp"></div>
          <dl class="verdict-figures">
            <div class="vf-profit"><dt>Estimated net profit</dt><dd id="profit" class="num"></dd></div>
            <div class="vf-max">
              <dt>Pay at most <span class="vf-target">for <input id="target" type="number" step="1" value="${minProfit}" aria-label="Target profit"> profit</span></dt>
              <dd><strong id="max_price"></strong></dd>
            </div>
            <div><dt>ROI</dt><dd id="roi" class="num">—</dd></div>
            <div><dt>Confidence</dt><dd>${lowConfidence
              ? '<span class="confidence low" title="Thin comparable sales or a part that could not be identified">Low</span>'
              : '<span class="confidence" title="Every part priced from solid comparable data">High</span>'}</dd></div>
          </dl>
        </div>
        <div class="verdict-card">
          <h3>Costs and fees</h3>
          <table class="cost-table">
            <tr class="total"><td>Parts value</td><td class="num" id="parts_value"></td></tr>
            <tr><td><i class="sw seg-price"></i>Price</td>
                <td class="num"><input id="r_price" type="number" step="0.01" value="${d.price.toFixed(2)}" aria-label="Price"></td></tr>
            <tr><td><i class="sw seg-shipping"></i>Shipping</td>
                <td class="num"><input id="r_shipping" type="number" step="0.01" value="${d.shipping.toFixed(2)}" aria-label="Shipping"></td></tr>
            <tr><td><i class="sw seg-tax"></i>Sales tax (${(taxRate * 100).toFixed(2)}%)</td><td class="num" id="tax"></td></tr>
            <tr class="total"><td>All-in cost</td><td class="num" id="all_in"></td></tr>
          </table>
          <div class="spread-block">
            <div class="spread" id="spread" aria-hidden="true"></div>
            <p class="spread-legend">How the parts value splits:
              <span><i class="sw seg-price"></i>price</span><span><i class="sw seg-shipping"></i>shipping</span><span><i class="sw seg-tax"></i>tax</span><span><i class="sw seg-profit"></i>profit</span></p>
          </div>
        </div>
        <button type="button" id="to_desk" class="btn btn-primary eval-desk">Review in deal desk</button>
        <p class="hint eval-desk-note">Opens the listing on the deal desk to check seller claims and plan an offer.</p>
      </aside>`;
    result.style.display = "grid";
    evalEmpty.hidden = true;

    // The identified parts, drawn on the bench with their sold prices.
    const drawn = d.parts.filter(p => p.model);
    bench.hidden = !drawn.length;
    bench.innerHTML = drawn.length
      ? `<figcaption class="bench-caption"><span>Parts found</span></figcaption>
         <div class="bench-items">${window.Parts.items(drawn)}</div>`
      : "";
    result.querySelector(".eval-main").appendChild(bench);
    result.querySelector("#to_desk").addEventListener("click", sendToDesk);

    // Buttons add and remove part rows.
    result.querySelector("#add_part").addEventListener("click", () => {
      const tbody = result.querySelector("#part_rows");
      tbody.insertAdjacentHTML("beforeend", addPartRow());
      const row = tbody.lastElementChild;
      const name = row.querySelector(".part-name");
      name.addEventListener("change", () => lookupRow(row));
      name.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); name.blur(); } });
      row.querySelector(".part-type").addEventListener("change", () => lookupRow(row));
      name.focus();
      recalc();
    });
    result.querySelector("#part_rows").addEventListener("click", e => {
      if (e.target.classList.contains("remove")) {
        e.target.closest("tr").remove();
        recalc();
      }
    });
    recalc();
  }

  function recalc() {
    // A blank or negative price or shipping, or a negative part value, would fake a cheaper listing.
    const amounts = [...result.querySelectorAll("#part_rows .value, #r_price, #r_shipping")];
    const invalid = amounts.filter(input => (input.value === "" && !input.classList.contains("value"))
      || !input.validity.valid || Number(input.value) < 0);
    amounts.forEach(input => invalid.includes(input) ? input.setAttribute("aria-invalid", "true") : input.removeAttribute("aria-invalid"));
    if (invalid.length) {
      result.querySelector("#profit").textContent = "—";
      result.querySelector("#profit").className = "num bad";
      result.querySelector("#tax").textContent = "—";
      result.querySelector("#all_in").textContent = "—";
      result.querySelector("#roi").textContent = "—";
      result.querySelector("#stamp").outerHTML = '<div id="stamp"></div>';
      result.querySelector("#spread").innerHTML = "";
      result.querySelector("#max_price").textContent = "enter a price, shipping and part values of 0 or more";
      result.querySelector("#max_price").classList.add("is-note");
      return;
    }
    const value = [...result.querySelectorAll("#part_rows .value")].reduce((sum, input) => sum + num(input), 0);
    const price = num(result.querySelector("#r_price"));
    const shipping = num(result.querySelector("#r_shipping"));
    const tax = Math.round((taxOnShipping ? price + shipping : price) * taxRate * 100) / 100;
    const profit = value - price - shipping - tax;
    const target = num(result.querySelector("#target"));

    // Highest price that still leaves the target profit after shipping and tax.
    const maxPrice = taxOnShipping
      ? (value - target) / (1 + taxRate) - shipping
      : (value - target - shipping) / (1 + taxRate);

    result.querySelector("#parts_value").textContent = money(value);
    result.querySelector("#tax").textContent = money(tax);
    const allIn = price + shipping + tax;
    result.querySelector("#all_in").textContent = money(allIn);
    result.querySelector("#roi").textContent = allIn > 0 ? `${Math.round((profit / allIn) * 100)}%` : "—";
    const profitCell = result.querySelector("#profit");
    profitCell.textContent = money(profit);
    profitCell.className = "num " + (profit >= target ? "good" : "bad");
    result.classList.toggle("no-deal-card", profit < target);
    result.querySelector("#stamp").outerHTML = stamp(profit, target, lowConfidence).replace("<div ", '<div id="stamp" ');
    result.querySelector("#spread").innerHTML = spread(value, price, shipping, tax, profit);
    result.querySelector("#max_price").classList.toggle("is-note", !(maxPrice > 0));
    result.querySelector("#max_price").textContent = maxPrice > 0
      ? money(Math.floor(maxPrice * 100) / 100)
      : "nothing works, parts are worth less than shipping plus target";
  }

  // Any edit to a number in the result recalculates the profit.
  result.addEventListener("input", recalc);

  linkForm.addEventListener("submit", e => {
    e.preventDefault();
    evaluate({ link: document.getElementById("link").value }, linkForm.querySelector("button"));
  });

  manualForm.addEventListener("submit", e => {
    e.preventDefault();
    evaluate({ ...loaded, title: titleBox.value, description: descriptionBox.value,
               price: priceBox.value, shipping: shippingBox.value },
             manualForm.querySelector("button[type=submit]"));
  });

  document.getElementById("drop_loaded").addEventListener("click", () => setLoaded(null));
});
