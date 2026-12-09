// The evaluator page: real /api/evaluate and /api/price answers, edits recalculated in the browser.
const { test, expect } = require("./fixtures");

test("editing, adding and removing parts recalculates profit and the price ceiling", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#manual summary").click();
  await page.locator("#title").fill("AMD Ryzen 7 5800X3D + ASUS ROG Strix X570-E Gaming + Corsair 64GB (2 x 32GB) DDR4 3600");
  await page.locator("#price").fill("500");
  await page.locator("#shipping").fill("0");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();

  // 300 + 200 + 100 = 600 parts. Tax 7.5% of 500 = 37.50. Profit 600 - 537.50 = 62.50.
  await expect(page.locator("#parts_value")).toHaveText("$600.00");
  await expect(page.locator("#tax")).toHaveText("-$37.50");
  await expect(page.locator("#profit")).toHaveText("$62.50");
  // Ceiling for the $20 default target: (600 - 20) / 1.075 - 0 = 539.53
  await expect(page.locator("#max_price")).toHaveText("$539.53");

  const cpuValue = page.locator("#part_rows tr").filter({ hasText: "Ryzen 7 5800X3D" }).locator("input.value");
  await cpuValue.fill("400");
  await expect(page.locator("#parts_value")).toHaveText("$700.00");
  await expect(page.locator("#profit")).toHaveText("$162.50");

  await page.getByRole("button", { name: "Add part" }).click();
  const added = page.locator("#part_rows tr.added");
  await added.locator(".part-type").selectOption("gpu");
  const priced = page.waitForResponse(r => r.url().endsWith("/api/price"));
  await added.locator(".part-name").fill("RTX 3060 12GB");
  await added.locator(".part-name").press("Enter");
  await priced;
  await expect(added.locator("input.value")).toHaveValue("250.00");
  await expect(page.locator("#parts_value")).toHaveText("$950.00");

  await added.getByRole("button", { name: "Remove this part" }).click();
  await expect(page.locator("#parts_value")).toHaveText("$700.00");

  await page.locator("#r_price").fill("700");
  // tax 52.50; profit 700 - 752.50 = -52.50, below target
  await expect(page.locator("#profit")).toHaveText("-$52.50");
  await expect(page.locator("#profit")).toHaveClass(/bad/);
});

test("an unknown part model reports the lookup error and values the part at zero", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#manual summary").click();
  await page.locator("#title").fill("Ryzen 5 3600");
  await page.locator("#price").fill("50");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();
  await expect(page.locator("#profit")).toBeVisible();
  const before = await page.locator("#parts_value").innerText();
  await page.getByRole("button", { name: "Add part" }).click();
  const added = page.locator("#part_rows tr.added");
  await added.locator(".part-type").selectOption("gpu");
  await added.locator(".part-name").fill("Totally Fake Card 9000");
  const priced = page.waitForResponse(r => r.url().endsWith("/api/price"));
  await added.locator(".part-name").press("Enter");
  await priced;
  await expect(added.locator(".lookup")).not.toHaveText("looking up...");
  await expect(added.locator("input.value")).toHaveValue("0.00");
  await expect(page.locator("#parts_value")).toHaveText(before);
});

test("server validation errors reach the page", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#link").fill("not a listing");
  await page.getByRole("button", { name: "Load from eBay" }).click();
  await expect(page.locator("#error")).toHaveText("That doesn't look like an eBay listing link or item number.");

  await page.locator("#manual summary").click();
  await page.locator("#title").fill("");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();
  await expect(page.locator("#error")).toHaveText("Enter an eBay link, or a title and price.");
});

test("an eBay link without a shipping cost loads with a visible note", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#link").fill("226000000001");
  await page.getByRole("button", { name: "Load from eBay" }).click();
  await expect(page.locator("#result h2")).toHaveText("MSI GeForce RTX 3060 Ventus 2X 12GB GDDR6 Graphics Card");
  await expect(page.locator("#r_shipping")).toHaveValue("0.00");
  await expect(page.locator("#result .flags")).toContainText("Shipping cost unknown");
  await page.locator("#manual summary").click();
  await expect(page.locator("#loaded_note")).toBeVisible();
  await expect(page.locator("#loaded_note span")).toHaveText("Also uses the 2 item specifics from the loaded listing.");
});

test("a blank or negative price never produces a Buy verdict", async ({ page }) => {
  await page.goto("/evaluate");
  await page.locator("#manual summary").click();
  await page.locator("#title").fill("AMD Ryzen 7 5800X3D + ASUS ROG Strix X570-E Gaming + Corsair 64GB (2 x 32GB) DDR4 3600");
  await page.locator("#price").fill("700");
  await page.locator("#manual_form").getByRole("button", { name: "Evaluate" }).click();
  await expect(page.locator("#stamp")).toContainText("Pass");

  for (const bad of ["", "-200"]) {
    await page.locator("#r_price").fill(bad);
    await expect(page.locator("#r_price")).toHaveAttribute("aria-invalid", "true");
    await expect(page.locator("#profit")).toHaveText("—");
    await expect(page.locator("#stamp")).not.toContainText(/Buy|Check|Pass/);
    await expect(page.locator("#max_price")).toHaveText("enter a price, shipping and part values of 0 or more");
  }
  await page.locator("#r_shipping").fill("-5");
  await page.locator("#r_price").fill("700");
  await expect(page.locator("#r_price")).not.toHaveAttribute("aria-invalid", "true");
  await expect(page.locator("#r_shipping")).toHaveAttribute("aria-invalid", "true");
  await expect(page.locator("#profit")).toHaveText("—");
  await page.locator("#r_shipping").fill("0");
  await expect(page.locator("#profit")).toHaveText("-$152.50"); // 600 - (700 + 52.50)
  await expect(page.locator("#stamp")).toContainText("Pass");
});
