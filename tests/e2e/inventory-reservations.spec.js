// Inventory stage, reservation, release and delete through the real /inventory UI.
// The fixture server (tests/e2e_server.py) points inventory at its scratch folder,
// so these tests never read or write data/inventory.json.
const { test, expect } = require("./fixtures");

// Every test in this file shares the fixture server's one scratch shelf.
test.describe.configure({ mode: "serial" });

const BUILD = "Complete Gaming Flip around RTX 3060 Ti";

async function clearShelf(request) {
  const state = await (await request.get("/api/inventory")).json();
  for (const key of new Set((state.reservations || []).map(r => r.build_key))) {
    expect((await request.delete("/api/reservations", { data: { build_key: key } })).ok()).toBeTruthy();
  }
  for (const it of state.items || []) {
    expect((await request.delete(`/api/inventory/${it.id}`)).ok()).toBeTruthy();
  }
}

async function addItem(request, body) {
  const res = await request.post("/api/inventory", { data: body });
  expect(res.status()).toBe(201);
  return (await res.json()).item;
}

test.beforeEach(async ({ request }) => clearShelf(request));
test.afterAll(async ({ request }) => clearShelf(request));

test("reserved part cannot be removed until its hold is released; other holds stay", async ({ page, request, dialogs }) => {
  const gpu = await addItem(request, { category: "gpu", name: "RTX 3060 Ti", unit_cost: 180, stage: "received" });
  const paste = await addItem(request, { category: "other", name: "Thermal paste tube", unit_cost: 5, quantity: 3, stage: "tested" });
  const other = await request.post("/api/reservations", { data: { build_key: "bench-kit", allocations: [{ id: paste.id, qty: 2 }] } });
  expect(other.status()).toBe(201);

  await page.goto("/inventory");
  const status = page.locator("#inv-status");
  const gpuRow = page.locator(`tr[data-id="${gpu.id}"]`);
  const pasteRow = page.locator(`tr[data-id="${paste.id}"]`);
  const holds = page.locator("#reservations-list");
  await expect(gpuRow).toContainText("Received, untested");

  // Stage: received -> tested through the row's stage menu.
  await gpuRow.getByLabel("Change stage of RTX 3060 Ti").selectOption("tested");
  await expect(status).toContainText("RTX 3060 Ti is now tested");
  await expect(gpuRow).toContainText("Tested");

  // Reserve through the suggested build card.
  await page.locator("#tab-builds").click();
  const card = page.locator("#builds-list details.build-item", { hasText: BUILD });
  if (!(await card.evaluate(d => d.open))) await card.locator("summary").click();
  await card.getByRole("button", { name: "Reserve parts" }).click();
  await expect(status).toContainText(`Reserved shelf parts for "${BUILD}"`);
  await expect(holds.locator("tr", { hasText: BUILD })).toContainText("1 × RTX 3060 Ti");
  await expect(holds.locator("tr", { hasText: "bench-kit" })).toContainText("2 × Thermal paste tube");
  await page.locator("#tab-parts").click();
  await expect(gpuRow).toContainText("1 reserved");

  // Removing the reserved row is refused with guidance, and nothing changes.
  await gpuRow.getByRole("button", { name: "Remove RTX 3060 Ti" }).click();
  await expect(status).toContainText(`1 unit(s) of 'RTX 3060 Ti' are reserved for "${BUILD}". Release the reservation first`);
  expect(dialogs.messages).toEqual(["Remove RTX 3060 Ti from inventory?"]);
  await expect(gpuRow).toContainText("1 reserved");
  let state = await (await request.get("/api/inventory")).json();
  expect(state.items.map(i => i.id).sort()).toEqual([gpu.id, paste.id].sort());
  expect(state.reservations.map(r => [r.item_id, r.build_key, r.qty]).sort()).toEqual(
    [[gpu.id, BUILD, 1], [paste.id, "bench-kit", 2]].sort());

  // Release from the reserved-parts table, then remove.
  await page.locator("#tab-builds").click();
  await expect(holds.locator("tr", { hasText: BUILD })).toBeVisible();
  await holds.locator("tr", { hasText: BUILD }).getByRole("button", { name: "Release" }).click();
  await expect(status).toContainText(`Released parts held for "${BUILD}"`);
  await expect(holds.locator("tr", { hasText: BUILD })).toHaveCount(0);
  await page.locator("#tab-parts").click();
  await expect(gpuRow).not.toContainText("reserved");

  await gpuRow.getByRole("button", { name: "Remove RTX 3060 Ti" }).click();
  await expect(status).toContainText("Removed RTX 3060 Ti");
  await expect(gpuRow).toHaveCount(0);

  // The unrelated row and its hold are untouched.
  await expect(pasteRow).toContainText("2 reserved");
  await page.locator("#tab-builds").click();
  await expect(holds.locator("tr", { hasText: "bench-kit" })).toContainText("2 × Thermal paste tube");
  state = await (await request.get("/api/inventory")).json();
  expect(state.items.map(i => [i.id, i.quantity])).toEqual([[paste.id, 3]]);
  expect(state.reservations.map(r => [r.item_id, r.build_key, r.qty])).toEqual([[paste.id, "bench-kit", 2]]);
});

test("an expired hold does not block removal", async ({ page, request }) => {
  const gpu = await addItem(request, { category: "gpu", name: "RTX 3060 Ti", unit_cost: 180, stage: "tested" });
  const past = new Date(Date.now() - 60_000).toISOString().replace(/\.\d+Z$/, "Z");
  const res = await request.post("/api/reservations", {
    data: { build_key: "stale-plan", allocations: [{ id: gpu.id, qty: 1 }], expires_at: past },
  });
  expect(res.status()).toBe(201);

  await page.goto("/inventory");
  const gpuRow = page.locator(`tr[data-id="${gpu.id}"]`);
  await expect(gpuRow).toBeVisible();
  await expect(gpuRow).not.toContainText("reserved");
  await expect(page.locator("#reservations-list")).not.toContainText("stale-plan");

  await gpuRow.getByRole("button", { name: "Remove RTX 3060 Ti" }).click();
  await expect(page.locator("#inv-status")).toContainText("Removed RTX 3060 Ti");
  await expect(gpuRow).toHaveCount(0);
  const state = await (await request.get("/api/inventory")).json();
  expect(state.items).toEqual([]);
});
