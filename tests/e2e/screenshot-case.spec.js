// The user's screenshot listing (tests/fixtures/history_combo.json), through every entry point.
// Title: CPU + board + RAM. Description: "My PC ran a heavy EVGA RTX 3090 Ti FTW3 in that slot" is history.
// Fixture prices: CPU 300, board 200, RAM 100, GPU 1500. Tax 7.5% on price + shipping.
//   cost = 1000 + 7.04 + round(0.075 * 1007.04, 2) = 1007.04 + 75.53 = 1082.57
//   parts without the GPU = 600, profit = 600 - 1082.57 = -482.57
const { test, expect } = require("./fixtures");
const combo = require("../fixtures/history_combo.json");

test("scanner keeps the screenshot combo out of the deal feed and reports why", async ({ page }) => {
  const pageErrors = [];
  page.on("pageerror", e => pageErrors.push(e.message));
  await page.goto("/scanner/advanced");
  // Whole PCs and CPU, board and RAM combos never qualify as deals. They stay in the specialist tools.
  await expect(page.locator("#coverage")).toContainText("search complete");
  await expect(page.locator("#deals-container article.receipt").filter({ hasText: "5800X3D" })).toHaveCount(0);
  // An empty feed explains itself instead of showing a bare zero.
  await expect(page.locator("#deals-container [data-feed-state]")).toBeVisible();
  await expect(page.locator("#kpi-deals")).toHaveText("0");
  // The rejection is counted in the scan details, not shown as a deal.
  await page.locator("#scan-details-toggle").click();
  await expect(page.locator("#decision-diagnostics")).toContainText("Rejected");
  // The old profit-target filters are gone.
  await expect(page.locator("#min_profit")).toHaveCount(0);
  await expect(page.locator("#hide_hc_loss")).toHaveCount(0);
  // Filters, presets and the table view run without script errors.
  await page.locator("#filters-toggle").click();
  await page.getByRole("button", { name: "Needed now" }).click();
  await expect(page.locator("#shelf_only")).toBeChecked();
  await page.keyboard.press("Escape");
  await page.locator('.view-toggle [data-view="table"]').click();
  expect(pageErrors).toEqual([]);
});

test("evaluator scores the pasted screenshot combo as a loss without the history GPU", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#manual summary").click();
  await page.locator("#title").fill(combo.title);
  await page.locator("#description").fill(combo.description.join("\n"));
  await page.locator("#price").fill("1000");
  await page.locator("#shipping").fill("7.04");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();

  const rows = page.locator("#part_rows tr");
  await expect(page.locator("#parts_value")).toBeVisible();
  expect((await rows.allInnerTexts()).join("\n")).not.toMatch(/3090/);
  await expect(page.locator("#parts_value")).toHaveText("$600.00");
  await expect(page.locator("#tax")).toHaveText("$75.53");
  await expect(page.locator("#profit")).toHaveText("-$482.57");
  await expect(page.locator("#result .flags li").filter({ hasText: /bent pin|damage|broken/i })).toHaveCount(0);
});
