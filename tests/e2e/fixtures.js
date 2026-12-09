// Shared setup for the browser suite.
// - Every request outside the loopback app is aborted, so fonts and marketplace links never leave the machine.
// - Clipboard writes are replaced with a recorder; nothing reaches the system clipboard.
// - Dialogs are recorded and accepted unless a test changes `dialogs.answer`.
const base = require("@playwright/test");

const test = base.test.extend({
  dialogs: [async ({ page }, use) => {
    const log = { messages: [], answer: true };
    page.on("dialog", d => { log.messages.push(d.message()); log.answer ? d.accept() : d.dismiss(); });
    await use(log);
  }, { auto: true }],
  page: async ({ page, baseURL }, use) => {
    const external = [];
    await page.context().route(url => !url.href.startsWith(baseURL + "/"), route => {
      external.push(route.request().url());
      return route.abort();
    });
    await page.addInitScript(() => {
      window.__copied = [];
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: { writeText: async text => { window.__copied.push(text); } },
      });
    });
    await use(page);
    // Only font stylesheets are expected outside the app. Anything else is a leak to investigate.
    const unexpected = external.filter(u => !u.startsWith("https://fonts.googleapis.com/"));
    base.expect(unexpected, "unexpected external requests").toEqual([]);
  },
});

/** Fill the manual intake form and wait for the analysis workspace. */
async function reviewListing(page, { kind = "pc", intent, title, text = "", price, url = "", condition } = {}) {
  if (await page.locator("#toggle-intake").isVisible()) {
    if ((await page.locator("#toggle-intake").getAttribute("aria-expanded")) === "false") await page.locator("#toggle-intake").click();
  }
  await page.locator("#kind").selectOption(kind);
  if (intent) await page.locator("#intent").selectOption(intent);
  if (condition) await page.locator("#condition").fill(condition);
  await page.locator("#listing-url").fill(url);
  await page.locator("#listing-title").fill(title);
  await page.locator("#price").fill(String(price));
  await page.locator("#listing-text").fill(text);
  const response = page.waitForResponse(r => r.url().endsWith("/api/desk/analyze"));
  await page.getByRole("button", { name: "Review listing evidence" }).click();
  await response;
  await base.expect(page.locator("#workspace")).toBeVisible();
}

/** The analyzed part row for one part name ("CPU", "GPU", ...). */
function partFact(page, name) {
  return page.locator(".part-fact").filter({ has: page.locator(":scope > span", { hasText: new RegExp(`^${name}$`) }) });
}

module.exports = { test, expect: base.expect, reviewListing, partFact };
