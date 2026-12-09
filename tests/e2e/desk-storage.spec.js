// Browser-local persistence: save, reload, checklist evidence, delete, and storage failures.
// Each test gets a fresh browser context, so localStorage never carries between tests or touches a real profile.
const { test, expect, reviewListing } = require("./fixtures");

const KEY = "pc-deal-desk-v1";
const tab = (page, name) => page.getByRole("tab", { name });
const savedCard = (page, title) => page.locator(".saved-card").filter({ hasText: title });

test("a saved deal keeps costs, seller claims and personal checks apart across reload, then deletes", async ({ page, dialogs }) => {
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: "EVGA RTX 3060 12GB XC", text: "12GB card, seller says tested.", price: 210 });
  await tab(page, "2. Costs & offer").click();
  await page.locator("#budget").fill("230");
  await page.locator("#save-deal").click();
  await expect(page.locator("#desk-status")).toHaveText(/Deal saved in this browser/);
  await expect(page.locator("#capture-label")).toHaveText("Saved in this browser");

  await tab(page, "3. Seller & pickup").click();
  const total = await page.locator("#pickup-checklist input").count();
  await expect(page.locator("#verified-count")).toHaveText(`0/${total} personally checked`);
  // Seller assurances are text evidence; they never tick a personal check.
  await page.locator("#seller-reply").fill("It passed every test, GPU-Z attached, all checks done.");
  await expect(page.locator("#verified-count")).toHaveText(`0/${total} personally checked`);
  await page.locator('[data-check="identity"]').check();
  await page.locator("#pickup-notes").fill("Serial matched box.");
  await expect(page.locator("#verified-count")).toHaveText(`1/${total} personally checked`);

  await page.reload();
  await expect(page.locator("#workspace")).toBeHidden();
  await savedCard(page, "EVGA RTX 3060 12GB XC").locator("[data-load]").click();
  await expect(page.locator("#desk-status")).toHaveText(/Opened saved deal/);
  await expect(page.locator("#deal-title")).toHaveText("EVGA RTX 3060 12GB XC");
  await expect(page.locator("#budget")).toHaveValue("230");
  await expect(page.locator("#seller-reply")).toHaveValue(/passed every test/);
  await expect(page.locator("#pickup-notes")).toHaveValue("Serial matched box.");
  await expect(page.locator('[data-check="identity"]')).toBeChecked();
  await expect(page.locator('[data-check="meet"]')).not.toBeChecked();
  await expect(page.locator("#verified-count")).toHaveText(`1/${total} personally checked`);

  // Declining the confirmation keeps the deal.
  dialogs.answer = false;
  await savedCard(page, "EVGA RTX 3060 12GB XC").getByRole("button", { name: "Remove saved deal" }).click();
  await expect(savedCard(page, "EVGA RTX 3060 12GB XC")).toHaveCount(1);
  dialogs.answer = true;
  await savedCard(page, "EVGA RTX 3060 12GB XC").getByRole("button", { name: "Remove saved deal" }).click();
  await expect(page.locator("#desk-status")).toHaveText(/Saved deal removed/);
  await expect(page.locator(".saved-card")).toHaveCount(0);
  expect(dialogs.messages).toEqual(["Remove this saved deal from this browser?", "Remove this saved deal from this browser?"]);
  await page.reload();
  await expect(page.locator(".saved-card")).toHaveCount(0);
  expect(JSON.parse(await page.evaluate(k => localStorage.getItem(k), KEY))).toEqual([]);
});

test("a saved deal reopened with changed listing text stays flagged as stale", async ({ page }) => {
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: "PNY RTX 3060 12GB", text: "12GB.", price: 190 });
  await page.locator("#save-deal").click();
  await page.locator("#toggle-intake").click();
  await page.locator("#listing-text").fill("12GB. Fans replaced last month."); // autosaves the edit
  await expect(page.locator("#stale-warning")).toBeVisible();
  await page.reload();
  await savedCard(page, "PNY RTX 3060 12GB").locator("[data-load]").click();
  await expect(page.locator("#listing-text")).toHaveValue("12GB. Fans replaced last month.");
  await expect(page.locator("#stale-warning")).toBeVisible();
  await expect(page.locator("#max-offer")).toHaveText("Review needed");
  for (const button of await page.locator("[data-copy]").all()) await expect(button).toBeDisabled();
});

test("corrupt saved data shows a recovery message and is not overwritten by reading", async ({ page }) => {
  await page.addInitScript(k => { if (!sessionStorage.getItem("seeded")) { localStorage.setItem(k, "{not json"); sessionStorage.setItem("seeded", "1"); } }, KEY);
  await page.goto("/");
  await expect(page.locator("#desk-status")).toHaveText(/Saved deals could not be read/);
  await expect(page.locator(".saved-empty")).toBeVisible();
  expect(await page.evaluate(k => localStorage.getItem(k), KEY)).toBe("{not json");
  // The desk still works without saved deals.
  await reviewListing(page, { kind: "gpu", title: "RTX 3060 12GB", text: "12GB", price: 200 });
  await expect(page.locator("#max-offer")).toHaveText("Set a limit");
});

test("blocked storage keeps the deal usable and reports that saving failed", async ({ page }) => {
  await page.addInitScript(() => {
    const blocked = () => { throw new DOMException("blocked", "SecurityError"); };
    Storage.prototype.getItem = blocked;
    Storage.prototype.setItem = blocked;
    Storage.prototype.removeItem = blocked;
  });
  await page.goto("/");
  await expect(page.locator("#desk-status")).toHaveText(/Browser storage is blocked/);
  await reviewListing(page, { kind: "gpu", title: "RTX 3060 12GB", text: "12GB", price: 200 });
  await page.locator("#save-deal").click();
  await expect(page.locator("#desk-status")).toHaveText(/Could not save\. Browser storage is full or blocked/);
  await expect(page.locator("#capture-label")).not.toHaveText("Saved in this browser");
  await tab(page, "2. Costs & offer").click();
  await page.locator("#budget").fill("220");
  await expect(page.locator("#max-offer")).toHaveText("$204.65"); // 220 / 1.075 at the default 7.5% tax
});

test("a full storage quota fails the save without losing the open deal", async ({ page }) => {
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === "pc-deal-desk-v1") throw new DOMException("quota", "QuotaExceededError");
      return original.call(this, key, value);
    };
  });
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: "RTX 3060 12GB", text: "12GB", price: 200 });
  await page.locator("#save-deal").click();
  await expect(page.locator("#desk-status")).toHaveText(/Could not save/);
  await expect(page.locator(".saved-card")).toHaveCount(0);
  await expect(page.locator("#deal-title")).toHaveText("RTX 3060 12GB");
});

test("removing the open saved deal stops calling it saved", async ({ page }) => {
  await page.goto("/");
  await reviewListing(page, { kind: "gpu", title: "Gigabyte RTX 3060 12GB", text: "12GB", price: 200 });
  await page.locator("#save-deal").click();
  await expect(page.locator("#capture-label")).toHaveText("Saved in this browser");
  await savedCard(page, "Gigabyte RTX 3060 12GB").getByRole("button", { name: "Remove saved deal" }).click();
  await expect(page.locator(".saved-card")).toHaveCount(0);
  await expect(page.locator("#capture-label")).not.toHaveText("Saved in this browser");
  // Edits to the still-open deal must not silently recreate the removed record.
  await page.getByRole("tab", { name: "2. Costs & offer" }).click();
  await page.locator("#budget").fill("210");
  expect(JSON.parse(await page.evaluate(k => localStorage.getItem(k), KEY))).toEqual([]);
});
