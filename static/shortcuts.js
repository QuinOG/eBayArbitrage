// Keyboard shortcuts shared by every page.
//   /        focus the page's search field ([data-hotkey-search])
//   g then d/s/e/i   go to deal desk, scanner, evaluator or inventory
//   ?        show the shortcut list
//   any key named by [data-hotkey="x"] clicks that control
(function () {
  const dialog = document.getElementById("shortcuts-dialog");
  const openButton = document.getElementById("shortcuts-open");
  const routes = { d: "/", s: "/scanner", e: "/evaluate", i: "/inventory" };
  let gPressedAt = 0;

  function open() { if (dialog && !dialog.open) dialog.showModal(); }
  function close() { if (dialog && dialog.open) dialog.close(); }
  const visible = el => !!el && !el.disabled && el.getClientRects().length > 0;
  const typing = el => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

  if (openButton) openButton.addEventListener("click", open);
  if (dialog) dialog.addEventListener("click", e => {
    if (e.target === dialog || e.target.closest("[data-close-shortcuts]")) close();
  });

  document.addEventListener("keydown", e => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    if (typing(e.target)) {
      if (e.key === "Escape" && e.target.matches("[data-hotkey-search]")) e.target.blur();
      return;
    }
    const key = e.key;
    if (key === "?") { e.preventDefault(); dialog && dialog.open ? close() : open(); return; }
    if (document.querySelector("dialog[open]")) return;

    if (gPressedAt && Date.now() - gPressedAt < 1200 && routes[key]) {
      e.preventDefault();
      gPressedAt = 0;
      if (location.pathname !== routes[key]) location.href = routes[key];
      return;
    }
    gPressedAt = key === "g" ? Date.now() : 0;
    if (key === "g") return;

    if (key === "/") {
      const field = [...document.querySelectorAll("[data-hotkey-search]")].find(visible);
      if (field) { e.preventDefault(); field.focus(); if (field.select) field.select(); }
      return;
    }
    const target = [...document.querySelectorAll("[data-hotkey]")].find(el => el.dataset.hotkey === key && visible(el));
    if (target) { e.preventDefault(); target.click(); }
  });
})();
