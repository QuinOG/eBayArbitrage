// Untrusted listing text, keyboard tabs and phone-width layout.
const { test, expect, reviewListing } = require("./fixtures");

const PAYLOAD = `<img src=x onerror="window.__xss=1">"'&`;

test("listing, reply and comp text render as text on the desk and in saved deals", async ({ page }) => {
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: `RTX 3060 12GB ${PAYLOAD}`, text: `12GB <script>window.__xss=2</script>`, price: 200, condition: PAYLOAD });
  await page.locator("#save-deal").click();
  await expect(page.locator("#deal-title")).toHaveText(`RTX 3060 12GB ${PAYLOAD}`);
  await expect(page.locator(".saved-card [data-load]")).toContainText(PAYLOAD);
  await expect(page.locator("#deal-source")).toContainText(PAYLOAD);
  await page.locator(".part-fact details summary").first().click();
  await expect(page.locator(".part-fact blockquote").first()).toContainText(PAYLOAD);

  await page.getByRole("tab", { name: "2. Costs & offer" }).click();
  await page.locator("summary", { hasText: "Add a comp" }).click();
  await page.locator("#comp-model").fill(PAYLOAD);
  await page.locator("#comp-url").fill("javascript:window.__xss=3");
  await page.locator("#comp-date").fill("2026-01-02");
  await page.locator("#comp-condition").fill("Used");
  await page.locator("#comp-price").fill("240");
  await page.getByRole("button", { name: "Add comp reference" }).click();
  await expect(page.locator("#comp-error")).toHaveText("Use an http or https source URL.");
  await page.locator("#comp-url").fill("https://example.com/sold?x=\"><b>");
  await page.getByRole("button", { name: "Add comp reference" }).click();
  await expect(page.locator("#comps .comp-item a")).toHaveText(PAYLOAD);

  await page.reload();
  await page.locator(".saved-card [data-load]").click();
  await expect(page.locator("#comps .comp-item a")).toHaveText(PAYLOAD);
  expect(await page.evaluate(() => window.__xss)).toBeUndefined();
  expect(await page.locator("img[src=x], #comps b").count()).toBe(0);
});

test("a non-marketplace listing link is rejected by the server", async ({ page }) => {
  await page.goto("/");
  await page.locator("#listing-url").fill("javascript:alert(1)");
  await page.locator("#listing-title").fill("RTX 3060 12GB");
  await page.locator("#price").fill("200");
  // type=url accepts javascript: syntax, so the server must reject it.
  await page.getByRole("button", { name: "Review listing evidence" }).click();
  await expect(page.locator("#intake-error")).toHaveText("Use an https Facebook Marketplace or eBay listing link.");
  await expect(page.locator("#workspace")).toBeHidden();
});

test("evaluator renders a hostile title and added part as text", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#manual summary").click();
  await page.locator("#title").fill(`Ryzen 5 3600 ${PAYLOAD}`);
  await page.locator("#price").fill("50");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();
  await expect(page.locator("#result h2")).toHaveText(`Ryzen 5 3600 ${PAYLOAD}`);
  expect(await page.evaluate(() => window.__xss)).toBeUndefined();
  expect(await page.locator("#result img").count()).toBe(0);
});

test("deal tabs follow the ARIA keyboard pattern", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Load used GPU" }).click();
  const evidence = page.getByRole("tab", { name: "1. Evidence" });
  const money = page.getByRole("tab", { name: "2. Costs & offer" });
  const seller = page.getByRole("tab", { name: "3. Seller & pickup" });
  await evidence.focus();
  await page.keyboard.press("ArrowRight");
  await expect(money).toBeFocused();
  await expect(money).toHaveAttribute("aria-selected", "true");
  await expect(page.locator("#panel-money")).toBeVisible();
  await expect(page.locator("#panel-evidence")).toBeHidden();
  await page.keyboard.press("End");
  await expect(seller).toBeFocused();
  await expect(page.locator("#panel-seller")).toBeVisible();
  await page.keyboard.press("ArrowRight");
  await expect(evidence).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(seller).toBeFocused();
  await page.keyboard.press("Home");
  await expect(evidence).toBeFocused();
  // Only the selected tab is in the Tab order.
  await expect(evidence).toHaveAttribute("tabindex", "0");
  await expect(money).toHaveAttribute("tabindex", "-1");
  await expect(seller).toHaveAttribute("tabindex", "-1");
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });

  const overflow = page => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

  test("desk workspace and every tab fit without horizontal scrolling", async ({ page }) => {
    await page.goto("/");
    expect(await overflow(page)).toBe(0);
    await page.getByRole("button", { name: "Load vague PC" }).click();
    await expect(page.locator("#workspace")).toBeVisible();
    for (const name of ["1. Evidence", "2. Costs & offer", "3. Seller & pickup"]) {
      await page.getByRole("tab", { name }).click();
      await page.locator(`#panel-${{ "1. Evidence": "evidence", "2. Costs & offer": "money", "3. Seller & pickup": "seller" }[name]} details`).evaluateAll(ds => ds.forEach(d => { d.open = true; }));
      expect(await overflow(page), `${name} overflows`).toBe(0);
    }
  });

  test("evaluator result fits without horizontal scrolling", async ({ page }) => {
    await page.goto("/evaluate");
    await page.locator("#manual summary").click();
    await page.locator("#title").fill("AMD Ryzen 7 5800X3D + ASUS ROG Strix X570-E + 64GB Corsair Dominator DDR4 Combo");
    await page.locator("#price").fill("1000");
    await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();
    await expect(page.locator("#profit")).toBeVisible();
    expect(await overflow(page)).toBe(0);
  });
});
