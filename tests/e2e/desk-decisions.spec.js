// Buying decisions through the real analyze API and the desk UI.
const { test, expect, reviewListing, partFact } = require("./fixtures");

const tab = (page, name) => page.getByRole("tab", { name });

test("GPU upgrade: counter above budget gets a bounded counter, a firm counter gets a pass", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Load used GPU" }).click();
  await expect(partFact(page, "GPU").locator("strong")).toHaveText("RTX 3060 12GB");
  // A GPU-only listing never asks about a CPU.
  await expect(page.locator("#questions")).not.toContainText("CPU");
  await expect(page.locator("#pickup-checklist")).toContainText("RTX 3060: distinguish 8GB and 12GB");

  // price 200 + pickup 10, tax 0. Budget 200 leaves 190 for the listing price.
  await expect(page.locator("#all-in")).toHaveText("$210.00");
  await expect(page.locator("#max-offer")).toHaveText("$190.00");
  await expect(page.locator("#next-action")).toHaveText("Counter below the limit");
  const draft = await page.locator("#next-draft").inputValue();
  expect(draft).toContain("Would you consider $190");
  expect(draft).not.toMatch(/\$2\d\d/); // never echoes the budget or the counter back

  await tab(page, "3. Seller & pickup").click();
  await page.locator("#seller-firm").check();
  await expect(page.locator("#next-action")).toHaveText("Pass on the firm price");
  await expect(page.locator("#next-draft")).toHaveValue(/pass at that price/);
  expect(await page.locator("#next-draft").inputValue()).not.toContain("190");

  // A number in the reply text is never taken as the confirmed counter.
  await page.locator("#seller-firm").uncheck();
  await page.locator("#seller-price").fill("");
  await page.locator("#seller-reply").fill("Lowest I'd go is $215.");
  await expect(page.locator("#next-action")).toHaveText("Confirm the counter price");

  await page.getByRole("button", { name: "Copy next reply" }).click();
  await expect(page.locator("#desk-status")).toHaveText(/Draft copied/);
  expect(await page.evaluate(() => window.__copied)).toEqual([await page.locator("#next-draft").inputValue()]);
});

test("vague i7 + RTX flip keeps unknowns honest and compares whole vs part-out", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Load vague PC" }).click();
  await expect(partFact(page, "CPU").locator("strong")).toHaveText("Unknown");
  await expect(partFact(page, "GPU").locator("strong")).toHaveText("Unknown");
  await expect(page.locator("#questions")).toContainText("full CPU model");
  await expect(page.locator("#questions")).toContainText("exact graphics card model");
  const first = await page.locator("#first-draft").inputValue();
  expect(first).toContain("full CPU model");
  expect(first).not.toMatch(/390|450/); // private ceiling and budget stay out of drafts

  // Inputs: price 400, repairs 30, pickup 20, tax 0, budget 450, target 100.
  // Whole: 650 gross - (65 + 5) fees - 40 ship = 540 net; profit 540 - 450 = 90; ceiling 540 - 100 - 50 = 390.
  // Parts: 500 gross - (50 + 6) - 50 = 394 net; profit -56; ceiling 394 - 100 - 50 = 244. Budget ceiling 400.
  await expect(page.locator("#all-in")).toHaveText("$450.00");
  await expect(page.locator("#max-offer")).toHaveText("$390.00");
  await expect(page.locator("#projected-profit")).toHaveText("$90.00");
  await expect(page.locator("#exit-comparison")).toContainText("Enter $0 for unsold parts in that scenario.");
  const table = page.locator("#exit-comparison table");
  const row = label => table.locator("tr").filter({ has: page.locator("th", { hasText: label }) });
  await expect(row("Gross proceeds").locator("td")).toHaveText(["$650.00", "$500.00"]);
  await expect(row("Net proceeds").locator("td")).toHaveText(["$540.00", "$394.00"]);
  await expect(row("Projected profit").locator("td")).toHaveText(["$90.00", "-$56.00"]);
  await expect(row("Max listing price for target").locator("td")).toHaveText(["$390.00", "$244.00"]);
  await expect(page.locator("#ceiling-math")).toContainText("Conditional ceiling");
  await expect(page.locator("#next-action")).toHaveText("Ask for the missing specs");

  await tab(page, "2. Costs & offer").click();
  await page.locator("#strategy").selectOption("parts");
  await expect(page.locator("#max-offer")).toHaveText("$244.00");
  await expect(page.locator("#projected-profit")).toHaveText("-$56.00");

  // Actual cash is recorded separately and never mixes with the forecast.
  await page.locator("#actual-fields summary").click();
  await page.locator("#actual-spent").fill("450");
  await expect(page.locator("#actual-result")).toContainText("Enter all three actual cash amounts");
  await page.locator("#actual-recovered").fill("300");
  await page.locator("#actual-selling").fill("20");
  await expect(page.locator("#actual-result")).toHaveText(
    "Cash position to date; inventory remains separate: $300.00 recovered − $20.00 selling costs − $450.00 acquisition = -$170.00.");
  await expect(page.locator("#projected-profit")).toHaveText("-$56.00");
  await page.locator("#sales-complete").check();
  await expect(page.locator("#actual-result")).toContainText("Realized profit after all sales and costs");
});

test("re-reviewing with different part models clears resale estimates", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Load vague PC" }).click();
  await expect(page.locator("#max-offer")).toHaveText("$390.00");
  await expect(page.locator("#whole-resale")).toHaveValue("650");

  await page.locator("#toggle-intake").click();
  await page.locator("#listing-text").fill("Gaming PC. CPU: Intel Core i7-8700. GPU: MSI RTX 3060 12GB. 16GB DDR4.");
  await page.getByRole("button", { name: "Review listing evidence" }).click();
  await expect(page.locator("#desk-status")).toHaveText(/Part identities changed/);
  await expect(partFact(page, "GPU").locator("strong")).toHaveText("RTX 3060 12GB");
  await expect(page.locator("#whole-resale")).toHaveValue("");
  for (let i = 0; i < 6; i++) await expect(page.locator(`#estimate-${i}`)).toHaveValue("");
  // A flip ceiling needs an estimate for the chosen strategy, so no limit is shown until one is entered.
  await expect(page.locator("#max-offer")).toHaveText("Set a limit");
});

test("stale evidence blocks drafts, price limits and explicit saves until reviewed again", async ({ page }) => {
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: "Zotac RTX 3060 12GB", text: "Works. 12GB.", price: 180 });
  await tab(page, "2. Costs & offer").click();
  await page.locator("#budget").fill("220");
  await expect(page.locator("#max-offer")).not.toHaveText("Review needed");

  await page.locator("#toggle-intake").click();
  await page.locator("#listing-title").fill("Zotac RTX 3060 8GB");
  await expect(page.locator("#stale-warning")).toBeVisible();
  await expect(page.locator("#max-offer")).toHaveText("Review needed");
  await expect(page.locator("#next-draft")).toHaveValue(/Review the listing evidence again/);
  for (const button of await page.locator("[data-copy]").all()) await expect(button).toBeDisabled();
  await page.locator("#save-deal").click();
  await expect(page.locator("#desk-status")).toHaveText("Review the changed listing evidence before saving.");
  expect(await page.evaluate(() => localStorage.getItem("pc-deal-desk-v1"))).toBeNull();

  await page.locator("#listing-title").fill("Zotac RTX 3060 12GB");
  await expect(page.locator("#stale-warning")).toBeHidden();
  for (const button of await page.locator("[data-copy]").all()) await expect(button).toBeEnabled();
});

test("invalid money blocks the offer and drafts with a specific message", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Load used GPU" }).click();
  await tab(page, "2. Costs & offer").click();

  await page.locator("#tax-rate").fill("150");
  await expect(page.locator("#money-error")).toHaveText("Tax rate must be 100% or less.");
  await expect(page.locator("#max-offer")).toHaveText("—");
  await expect(page.locator("#next-draft")).toHaveValue("Complete the costs before drafting a reply.");
  await expect(page.locator('[data-copy="next-draft"]')).toBeDisabled();

  await page.locator("#tax-rate").fill("0");
  await page.locator("#budget").fill("-5");
  await expect(page.locator("#money-error")).toHaveText("your all-in budget must be between 0 and 10,000,000.");

  await page.locator("#budget").fill("200");
  await page.locator("#toggle-intake").click();
  await page.locator("#price").fill("");
  await expect(page.locator("#money-error")).toHaveText("Enter price.");
  await page.locator("#price").fill("200");
  await expect(page.locator("#money-error")).toHaveText("");
  await expect(page.locator("#max-offer")).toHaveText("$190.00");
  await expect(page.locator('[data-copy="next-draft"]')).toBeEnabled();
});

test("eBay link intake loads through the fake Browse API and flags missing shipping", async ({ page }) => {
  await page.goto("/");
  await page.locator("#kind").selectOption("gpu");
  await page.locator("#ebay-link").fill("https://www.ebay.com/itm/226000000001");
  await page.getByRole("button", { name: "Load eBay listing" }).click();
  await expect(page.locator("#deal-title")).toHaveText("MSI GeForce RTX 3060 Ventus 2X 12GB GDDR6 Graphics Card");
  await expect(page.locator("#deal-source")).toContainText("eBay listing");
  await expect(page.locator("#part-evidence")).toContainText("eBay did not return a shipping cost");
  await expect(page.locator("#shipping")).toHaveValue("");
  await expect(page.locator("#money-error")).toHaveText("Enter shipping.");

  await page.locator("#toggle-intake").click();
  await page.locator("#ebay-link").fill("https://www.facebook.com/marketplace/item/123456789012/");
  await page.getByRole("button", { name: "Load eBay listing" }).click();
  await expect(page.locator("#intake-error")).toHaveText("Paste Facebook listing text. Only eBay links can be loaded.");
});
