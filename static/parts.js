// Drawings of the parts a listing contains, for the bench on both pages.
// Each part gets a top-down SVG (CPU, RAM, GPU, motherboard) and a paper price tag
// with its sold price from data/prices.csv.

window.Parts = (function () {
  // Text made safe to put inside HTML, including inside quoted attributes.
  function esc(text) {
    return (text == null ? "" : String(text))
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // A link that can only be http or https. Anything else (javascript:, data:) becomes "#".
  function safeUrl(url) {
    const s = url == null ? "" : String(url).trim();
    return /^https?:\/\//i.test(s) ? esc(s) : "#";
  }

  function money(n) {
    const abs = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (n < 0 ? "-$" : "$") + abs;
  }

  // Spread bar contents: the parts value split into price, shipping, tax and what you keep.
  // On a loss the bar is the cost, with a red tick where the parts value runs out.
  function spread(value, price, shipping, tax, profit) {
    const segs = [["price", price], ["shipping", shipping], ["tax", tax], ["profit", Math.max(0, profit)]]
      .filter(s => s[1] > 0)
      .map(([k, v]) => `<span class="seg seg-${k}" style="flex-grow:${v}"></span>`)
      .join("");
    const spent = price + shipping + tax;
    const mark = profit < 0 && spent > 0
      ? `<span class="spread-mark" style="left:${(Math.max(0, value) / spent) * 100}%"></span>`
      : "";
    return segs + mark;
  }

  // The verdict: an ink stamp for a buy, a check or a loss, plain text when profit is under target.
  function stamp(profit, target, low) {
    if (profit < 0) return `<div class="stamp pass"><b>Pass</b><span>${money(profit)}</span></div>`;
    if (profit < target) return `<div class="r-verdict">+${money(profit)}<span>under $${target}</span></div>`;
    return `<div class="stamp ${low ? "check" : "buy"}"><b>${low ? "Check" : "Buy"}</b><span>+${money(profit)}</span></div>`;
  }

  // Shared gradients, added to the page once.
  const DEFS = `
    <svg width="0" height="0" style="position:absolute" aria-hidden="true">
      <defs>
        <linearGradient id="p-ihs" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#f4f3ef"/><stop offset=".42" stop-color="#cfd0d0"/>
          <stop offset=".5" stop-color="#e4e4e1"/><stop offset="1" stop-color="#a7a9ab"/>
        </linearGradient>
        <linearGradient id="p-pcb" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#2f6a45"/><stop offset="1" stop-color="#1f4d31"/>
        </linearGradient>
        <linearGradient id="p-board" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#2c3036"/><stop offset="1" stop-color="#1c1f23"/>
        </linearGradient>
        <linearGradient id="p-gold" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#f0cf72"/><stop offset="1" stop-color="#b8862b"/>
        </linearGradient>
        <linearGradient id="p-alu" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#d9dadb"/><stop offset=".5" stop-color="#9fa2a6"/><stop offset="1" stop-color="#c4c6c8"/>
        </linearGradient>
        <linearGradient id="p-shroud" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#3d3e42"/><stop offset="1" stop-color="#202124"/>
        </linearGradient>
        <radialGradient id="p-fan" cx=".5" cy=".5" r=".5">
          <stop offset=".3" stop-color="#2a2b2e"/><stop offset="1" stop-color="#141416"/>
        </radialGradient>
      </defs>
    </svg>`;

  function ensureDefs() {
    if (!document.getElementById("p-ihs")) document.body.insertAdjacentHTML("afterbegin", DEFS);
  }

  function brand(model) {
    const m = model.toLowerCase();
    if (/ryzen|athlon|threadripper|\bfx\b|radeon|\brx\b/.test(m)) return "AMD";
    if (/core|i[3579]-|xeon|pentium|celeron|\barc\b/.test(m)) return "INTEL";
    if (/gtx|rtx|quadro/.test(m)) return "NVIDIA";
    return "";
  }

  function clip(text, n) {
    return text.length > n ? text.slice(0, n - 1) + "…" : text;
  }

  // CPU, top view: green substrate, nickel heat spreader, etched model.
  function cpu(model) {
    const pads = Array.from({ length: 9 }, (_, i) =>
      `<rect x="${20 + i * 9}" y="7" width="4" height="3" rx=".5" fill="url(#p-gold)"/>
       <rect x="${20 + i * 9}" y="110" width="4" height="3" rx=".5" fill="url(#p-gold)"/>`).join("");
    return `
      <svg class="obj" viewBox="0 0 120 120" style="--w:116px">
        <rect x="2" y="2" width="116" height="116" rx="6" fill="url(#p-pcb)"/>
        ${pads}
        <path d="M5 115 h9 l-9 -9z" fill="url(#p-gold)"/>
        <rect x="15" y="15" width="90" height="90" rx="9" fill="url(#p-ihs)"/>
        <rect x="15.5" y="15.5" width="89" height="89" rx="8.5" fill="none" stroke="rgba(0,0,0,.18)"/>
        <path d="M22 22 L98 98" stroke="rgba(255,255,255,.35)" stroke-width="10"/>
        <text class="etch" x="60" y="55" text-anchor="middle" font-size="8">${esc(brand(model))}</text>
        <text class="etch" x="60" y="67" text-anchor="middle" font-size="6.5">${esc(clip(model.toUpperCase(), 18))}</text>
      </svg>`;
  }

  // RAM stick: green PCB, black packages, gold contacts, a paper label.
  function ram(model) {
    const contacts = [];
    for (let x = 6; x < 196; x += 3.4) {
      if (x > 104 && x < 114) continue; // the key notch
      contacts.push(`<rect x="${x.toFixed(1)}" y="38" width="2.2" height="9" rx=".4" fill="url(#p-gold)"/>`);
    }
    const chips = Array.from({ length: 6 }, (_, i) =>
      `<rect x="${8 + i * 21}" y="9" width="17" height="20" rx="1" fill="#1b1b1d"/>
       <rect x="${8 + i * 21}" y="9" width="17" height="2" rx="1" fill="#3a3a3e"/>`).join("");
    const [size, ...rest] = model.split(" ");
    return `
      <svg class="obj" viewBox="0 0 200 48" style="--w:220px">
        <path d="M3 0 H197 a3 3 0 0 1 3 3 V48 H114 v-5 a3 3 0 0 0 -6 0 v5 H0 V3 a3 3 0 0 1 3 -3z" fill="url(#p-pcb)"/>
        ${chips}${contacts.join("")}
        <rect x="136" y="7" width="58" height="24" rx="2" fill="#f6f3ea"/>
        <text class="label" x="141" y="17" font-size="7.5">${esc(clip(size, 10))}</text>
        <text class="label dim" x="141" y="26" font-size="5.5">${esc(clip(rest.join(" "), 16))}</text>
      </svg>`;
  }

  // Graphics card: dark shroud, two fans, PCIe fingers.
  function gpu(model) {
    const blades = (cx, cy) => Array.from({ length: 9 }, (_, i) =>
      `<path d="M0 -8 C7 -11 12 -19 8 -27 L3 -27 C5 -19 2 -13 -3 -8Z" fill="#2d2e32"
              transform="translate(${cx} ${cy}) rotate(${i * 40})"/>`).join("");
    const fingers = Array.from({ length: 30 }, (_, i) =>
      i === 8 ? "" : `<rect x="${44 + i * 3.6}" y="88" width="2.4" height="9" rx=".4" fill="url(#p-gold)"/>`).join("");
    return `
      <svg class="obj" viewBox="0 0 220 98" style="--w:236px">
        <rect x="36" y="80" width="116" height="10" fill="#1f4d31"/>
        ${fingers}
        <rect x="0" y="0" width="220" height="84" rx="9" fill="url(#p-shroud)"/>
        <rect x="0.5" y="0.5" width="219" height="83" rx="8.5" fill="none" stroke="rgba(255,255,255,.08)"/>
        <circle cx="62" cy="42" r="33" fill="url(#p-fan)"/><circle cx="158" cy="42" r="33" fill="url(#p-fan)"/>
        ${blades(62, 42)}${blades(158, 42)}
        <circle cx="62" cy="42" r="9" fill="#232427" stroke="#3b3c40"/><circle cx="158" cy="42" r="9" fill="#232427" stroke="#3b3c40"/>
        <text class="etch light" x="110" y="80" text-anchor="middle" font-size="5.5">${esc(clip(model.toUpperCase(), 22))}</text>
      </svg>`;
  }

  // Motherboard, top view: socket, DIMM slots, heatsinks, PCIe slots.
  function board(model) {
    const dimms = Array.from({ length: 4 }, (_, i) =>
      `<rect x="${96 + i * 8}" y="14" width="4.5" height="70" rx="1" fill="#15171a" stroke="#3a3e44" stroke-width=".6"/>`).join("");
    const traces = Array.from({ length: 6 }, (_, i) =>
      `<path d="M${74} ${36 + i * 5} H${92}" stroke="#3a4048" stroke-width=".6"/>`).join("");
    return `
      <svg class="obj" viewBox="0 0 140 160" style="--w:150px">
        <rect x="0" y="0" width="140" height="160" rx="4" fill="url(#p-board)"/>
        ${traces}
        <rect x="8" y="8" width="16" height="70" rx="2" fill="url(#p-alu)"/>
        <rect x="28" y="8" width="56" height="12" rx="2" fill="url(#p-alu)"/>
        <rect x="32" y="28" width="40" height="44" rx="2" fill="#dcd8cc"/>
        <rect x="38" y="34" width="28" height="32" rx="1" fill="#c9c4b6"/>
        ${dimms}
        <rect x="8" y="96" width="96" height="6" rx="1" fill="#15171a" stroke="#3a3e44" stroke-width=".6"/>
        <rect x="8" y="118" width="62" height="5" rx="1" fill="#15171a" stroke="#3a3e44" stroke-width=".6"/>
        <rect x="96" y="108" width="34" height="34" rx="3" fill="url(#p-alu)"/>
        <text class="etch light" x="8" y="152" font-size="6">${esc(clip(model.toUpperCase(), 22))}</text>
      </svg>`;
  }

  function draw(part) {
    const model = part.model || part.name;
    if (part.name === "CPU") return cpu(model);
    if (part.name === "RAM") return ram(model);
    if (part.name === "GPU") return gpu(model);
    if (part.name === "Motherboard") return board(model);
    return "";
  }

  function tag(part) {
    const low = part.confidence !== "high";
    const sold = part.kind === "no data" ? "no sold data" : `${part.sales} sold`;
    return `
      <div class="tag ${low ? "low" : ""}">
        <span class="tag-name">${esc(part.model || part.name)}</span>
        <span class="tag-price">${money(part.value)}</span>
        <span class="tag-sold">${esc(sold)}${low ? " · check" : ""}</span>
      </div>`;
  }

  // The parts laid out on the bench, each with its price tag hanging below.
  // Fewer parts are drawn bigger, so a lone CPU still fills the bench.
  function items(parts) {
    ensureDefs();
    const order = { GPU: 0, Motherboard: 1, CPU: 2, RAM: 3 };
    const scale = parts.length === 1 ? 1.7 : parts.length === 2 ? 1.3 : 1;
    return `<div class="bench-row" style="--scale:${scale}">` + parts.slice()
      .sort((a, b) => (order[a.name] ?? 9) - (order[b.name] ?? 9))
      .map((p, i) => `
        <div class="bench-item" style="--tilt:${[-3, 2, -1.5, 2.5][i % 4]}deg">
          ${draw(p)}
          <span class="string"></span>
          ${tag(p)}
        </div>`).join("") + `</div>`;
  }

  // Line icons for each component type, drawn on a 24px grid.
  const ICONS = {
    cpu: '<rect x="6" y="6" width="12" height="12" rx="1.5"/><rect x="9.5" y="9.5" width="5" height="5" rx=".6"/><path d="M9.5 2.5V6M14.5 2.5V6M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
    gpu: '<rect x="2" y="5" width="20" height="12" rx="1.8"/><circle cx="8" cy="11" r="3.2"/><circle cx="16" cy="11" r="3.2"/><path d="M6 17v2.5h8V17"/>',
    ram: '<path d="M2.5 7.5h19v8h-19z"/><path d="M5.5 10h2.5v3H5.5zM10.75 10h2.5v3h-2.5zM16 10h2.5v3H16z"/><path d="M4.5 15.5v2M7 15.5v2M9.5 15.5v2M14.5 15.5v2M17 15.5v2M19.5 15.5v2"/>',
    mobo: '<rect x="3" y="3" width="18" height="18" rx="1.8"/><rect x="6.5" y="6.5" width="6" height="6" rx=".6"/><path d="M15.5 6v7M18 6v7M6.5 16h11M6.5 18.5h6"/>',
    storage: '<rect x="2.5" y="8" width="19" height="8" rx="1.2"/><path d="M5.5 10.5h5v3h-5z"/><path d="M13.5 12h3"/><circle cx="19" cy="12" r=".9"/>',
    psu: '<rect x="2.5" y="5" width="19" height="14" rx="1.8"/><circle cx="10" cy="12" r="4.2"/><path d="M10 7.8v8.4M5.8 12h8.4"/><path d="M17.5 9h1.5M17.5 12h1.5M17.5 15h1.5"/>',
    case: '<rect x="6" y="2.5" width="12" height="19" rx="1.8"/><circle cx="12" cy="15" r="3"/><path d="M9 6.5h6M9 9h6"/>',
    cooler: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="1.6"/><path d="M12 10.4c-.6-3 1-5.6 3.2-5.2 1.9.4.6 3.6-1.9 5.4M13.5 12.8c2.9 1 4.3 3.7 2.8 5.3-1.3 1.4-3.6-1.2-4-4.2M10.6 12.9c-2.3 2-5.4 2-6-.1-.5-1.9 2.9-2.3 5.6-1.2"/>',
    pc: '<rect x="2.5" y="4" width="12" height="9" rx="1.4"/><path d="M6 17.5h5M8.5 13v4.5"/><rect x="16.5" y="3" width="5" height="18" rx="1.2"/><path d="M18.3 6.5h1.4M18.3 9h1.4"/>',
    box: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5M12 22V12"/>',
    build: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  };

  // Which icon a listing or part should use: by part category, part name or scanner search.
  const ALIASES = {
    motherboard: "mobo", board: "mobo", combo: "mobo", "graphics card": "gpu", memory: "ram",
    desktop: "pc", "gaming pc": "pc", ssd: "storage", hdd: "storage", nvme: "storage", "power supply": "psu",
  };

  function iconKey(kind) {
    const k = String(kind || "").toLowerCase().trim();
    if (ICONS[k]) return k;
    if (ALIASES[k]) return ALIASES[k];
    for (const key of ["gpu", "cpu", "ram", "combo", "desktop"]) if (k.includes(key)) return ALIASES[key] || key;
    return "pc";
  }

  function icon(kind, cls = "ui-icon") {
    return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[iconKey(kind)]}</svg>`;
  }

  // Empty-state drawing: the component on a socket outline, like a part waiting on the bench.
  function scene(kind) {
    return `<svg class="empty-scene" viewBox="0 0 168 112" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <ellipse class="es-glow" cx="84" cy="64" rx="70" ry="38"/>
      <rect class="es-tray" x="28" y="24" width="112" height="76" rx="14"/>
      <path class="es-pin" d="M48 24v-8M68 24v-8M100 24v-8M120 24v-8M48 100v8M68 100v8M100 100v8M120 100v8M28 48h-8M28 76h-8M140 48h8M140 76h8"/>
      <path class="es-trace" d="M48 16h-8a4 4 0 0 0-4 4v4M120 108h8a4 4 0 0 0 4-4v-4"/>
      <rect class="es-tile" x="58" y="36" width="52" height="52" rx="13"/>
      <svg class="es-icon" x="70" y="48" width="28" height="28" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">${ICONS[iconKey(kind)]}</svg>
      <circle class="es-spark" cx="140" cy="22" r="9"/>
      <path class="es-spark-mark" d="M140 18v8M136 22h8"/>
    </svg>`;
  }

  // An empty state: a drawing, a heading, a line of help and an optional action.
  function empty(kind, title, text, action = "") {
    return `<div class="empty">${scene(kind)}<strong>${esc(title)}</strong>` +
      `${text ? `<span>${esc(text)}</span>` : ""}${action}</div>`;
  }

  // An https image URL from eBay, sized for a card. Anything else gives "".
  function imageUrl(url, size = 500) {
    const s = url == null ? "" : String(url).trim();
    if (!/^https:\/\//i.test(s)) return "";
    return esc(s.replace(/\/s-l\d+\.(jpg|jpeg|png|webp)/i, `/s-l${size}.$1`));
  }

  return { items, money, esc, safeUrl, spread, stamp, icon, empty, scene, imageUrl };
})();
