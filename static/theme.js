// Light by default. The header button switches themes and remembers the choice.
// Loaded in <head> so the saved theme applies before the page paints.
(function () {
  const root = document.documentElement;
  root.dataset.theme = "light";
  try {
    if (localStorage.getItem("theme") === "dark") delete root.dataset.theme;
  } catch (e) { /* storage blocked, stay light */ }

  document.addEventListener("DOMContentLoaded", function () {
    const button = document.getElementById("theme-toggle");
    if (!button) return;
    const sync = () => {
      const light = root.dataset.theme === "light";
      document.querySelector('meta[name="theme-color"]')?.setAttribute("content",light ? "#edf1f6" : "#171a21");
      button.setAttribute("aria-label", light ? "Switch to dark" : "Switch to light");
      button.title = light ? "Switch to dark" : "Switch to light";
    };
    sync();
    button.addEventListener("click", () => {
      const light = root.dataset.theme !== "light";
      if (light) root.dataset.theme = "light";
      else delete root.dataset.theme;
      try { localStorage.setItem("theme", light ? "light" : "dark"); } catch (e) { /* ignore */ }
      sync();
      // The chart reads no colors from JS, so CSS variables repaint it on their own.
    });
  });
})();
