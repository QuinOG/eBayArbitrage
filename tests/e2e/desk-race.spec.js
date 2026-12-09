// A slow analysis response must never overwrite the deal the user moved on to.
// The real server answers; the test only holds the response in the browser until it chooses to release it.
const { test, expect, reviewListing } = require("./fixtures");

async function holdFirstAnalysis(page) {
  let release;
  const released = new Promise(resolve => { release = resolve; });
  let held = false;
  let arrived;
  const heldArrived = new Promise(resolve => { arrived = resolve; });
  await page.route("**/api/desk/analyze", async route => {
    if (held) return route.continue();
    held = true;
    const response = await route.fetch();
    arrived();
    await released;
    await route.fulfill({ response });
  });
  return { release, heldArrived };
}

test("an old response that arrives after loading another deal is ignored", async ({ page }) => {
  await page.goto("/");
  const gate = await holdFirstAnalysis(page);
  await page.locator("#kind").selectOption("pc");
  await page.locator("#listing-title").fill("Old slow listing i5 desktop");
  await page.locator("#price").fill("300");
  await page.getByRole("button", { name: "Review listing evidence" }).click();
  await gate.heldArrived;

  await page.getByRole("button", { name: "Load used GPU" }).click();
  await expect(page.locator("#deal-title")).toHaveText("MSI RTX 3060 12GB used graphics card");

  const oldDone = page.waitForResponse(r => r.url().endsWith("/api/desk/analyze") && r.request().postDataJSON().title === "Old slow listing i5 desktop");
  gate.release();
  await oldDone;
  await page.evaluate(() => new Promise(r => setTimeout(r, 0))); // let the stale handler run
  await expect(page.locator("#deal-title")).toHaveText("MSI RTX 3060 12GB used graphics card");
  await expect(page.locator("#listing-title")).toHaveValue("MSI RTX 3060 12GB used graphics card");
  await expect(page.locator("#intake-error")).toHaveText("");
  await expect(page.locator("#desk-status")).toHaveText(/Demo inputs loaded/);
});

test("an old response that arrives after starting a new blank deal is ignored", async ({ page }) => {
  await page.goto("/");
  const gate = await holdFirstAnalysis(page);
  await page.locator("#kind").selectOption("gpu");
  await page.locator("#listing-title").fill("Slow RTX 3060 12GB");
  await page.locator("#price").fill("200");
  const submit = page.getByRole("button", { name: "Review listing evidence" });
  await submit.click();
  await gate.heldArrived;
  await page.getByRole("button", { name: "Add deal" }).click();
  await expect(page.locator("#listing-title")).toHaveValue("");

  const oldDone = page.waitForResponse(r => r.url().endsWith("/api/desk/analyze"));
  gate.release();
  await oldDone;
  await page.evaluate(() => new Promise(r => setTimeout(r, 0)));
  await expect(page.locator("#workspace")).toBeHidden();
  await expect(page.locator("#capture-label")).toHaveText("New deal");
  // The intake button is usable again for the new deal.
  await expect(submit).toBeEnabled();
  await reviewListing(page, { kind: "gpu", title: "Fresh RTX 3060 12GB", text: "12GB", price: 180 });
  await expect(page.locator("#deal-title")).toHaveText("Fresh RTX 3060 12GB");
});

test("a network failure during review shows a plain retry message and restores the button", async ({ page }) => {
  await page.goto("/");
  await page.route("**/api/desk/analyze", route => route.abort("connectionreset"));
  await page.locator("#listing-title").fill("RTX 3060 12GB");
  await page.locator("#price").fill("200");
  const submit = page.getByRole("button", { name: "Review listing evidence" });
  await submit.click();
  await expect(page.locator("#intake-error")).toHaveText("Could not reach the app. Check that it is running, then try again.");
  await expect(submit).toBeEnabled();
  await expect(page.locator("#workspace")).toBeHidden();
});
