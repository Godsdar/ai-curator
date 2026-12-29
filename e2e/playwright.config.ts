import { defineConfig, devices } from "@playwright/test";
import { SITE } from "./tests/stand.ts";

// The stack must be running with the imitation of the model: see "End-to-end tests" in the README.
export default defineConfig({
  testDir: "tests",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  forbidOnly: !!process.env.CI,
  // A test that passes only sometimes is a broken test.
  retries: 0,
  workers: 2,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: SITE,
    locale: "ru-RU",
    // The local certificate for HTTPS signs itself.
    ignoreHTTPSErrors: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
