// Browser suite for the deal desk, scanner and evaluator. Run with `npm run test:e2e`.
// The web server is a loopback fixture app (tests/e2e_server.py) with a fake eBay behind it.
const os = require("os");
const path = require("path");
const { defineConfig, devices } = require("@playwright/test");

const port = Number(process.env.E2E_PORT || 5012);

module.exports = defineConfig({
  testDir: "tests/e2e",
  fullyParallel: true,
  forbidOnly: true,
  retries: 0, // a retry would hide the first failure
  workers: 4,
  timeout: 30_000,
  expect: { timeout: 5_000 },
  reporter: [["list"]],
  // Traces of failed tests go to the OS temp folder, outside the repository.
  outputDir: path.join(os.tmpdir(), "deal-desk-e2e-results"),
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "retain-on-failure",
    serviceWorkers: "block",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: "python tests/e2e_server.py",
    url: `http://127.0.0.1:${port}/__e2e/ebay-calls`,
    env: { E2E_PORT: String(port), PYTHONDONTWRITEBYTECODE: "1" },
    reuseExistingServer: false, // never attach to a real app that happens to use this port
    timeout: 30_000,
  },
});
