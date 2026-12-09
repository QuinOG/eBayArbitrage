// The user's screenshot listing (tests/fixtures/history_combo.json), through every entry point.
// Title: CPU + board + RAM. Description: "My PC ran a heavy EVGA RTX 3090 Ti FTW3 in that slot" is history.
// Fixture prices: CPU 300, board 200, RAM 100, GPU 1500. Tax 7.5% on price + shipping.
//   cost = 1000 + 7.04 + round(0.075 * 1007.04, 2) = 1007.04 + 75.53 = 1082.57
//   parts without the GPU = 600, profit = 600 - 1082.57 = -482.57
const { test, expect, partFact } = require("./fixtures");
const combo = require("../fixtures/history_combo.json");

test("scanner prices the screenshot combo without the history GPU and hands it to the desk", async ({ page, request }) => {
  await page.goto("/scanner");
  // Default filters are on: high-confidence losses of -$10 or worse are hidden until toggled off.
  await expect(page.locator("#min_spec_only")).toBeChecked();
  await expect(page.locator("#hide_hc_loss")).toBeChecked();
  const card = page.locator("article.receipt").filter({ hasText: "5800X3D" });
  await expect(card).toHaveCount(0);
  // The loss filters live in the Filters menu.
  await page.locator("#filters-toggle").click();
  await page.locator("#hide_hc_loss").uncheck();
  await page.keyboard.press("Escape");
  await expect(card).toHaveCount(1);

  const partNames = await card.locator(".lines .l-name").allInnerTexts();
  expect(partNames.join("\n")).not.toMatch(/3090/);
  await expect(card.locator(".lines li").filter({ hasText: "Parts value" })).toContainText("$600.00");
  await expect(card.locator(".lines li").filter({ hasText: "Profit" })).toContainText("-$482.57");
  // "No bent pins on the CPU, no broken or damaged ports" and "no physical damage" deny damage.
  await expect(card.locator(".flags li").filter({ hasText: /bent pin|damage|broken/i })).toHaveCount(0);

  await card.getByRole("button", { name: "Review deal" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator("#workspace")).toBeVisible();
  await expect(page.locator("#deal-title")).toHaveText(combo.title);
  await expect(page.locator("#price")).toHaveValue("1000");
  await expect(page.locator("#shipping")).toHaveValue("7.04");
  await expect(partFact(page, "Motherboard").locator("strong")).toHaveText("ASUS X570-E GAMING");
  await expect(partFact(page, "GPU").locator("strong")).toHaveText("Unknown");
  // The import is consumed once; a reload must not re-import it.
  await page.reload();
  await expect(page.locator("#workspace")).toBeHidden();

  const { calls, fake_base } = await (await request.get("/__e2e/ebay-calls")).json();
  expect(fake_base).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  expect(calls.some(([, path, query]) => path.endsWith("/get_item_by_legacy_id") && query.includes(combo.item_id))).toBe(true);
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
