// @ts-check
import { defineConfig } from "@playwright/test";

const PORT = 4173;

/** The card in a browser: every door count on a phone, a tablet and a desktop (tests/e2e). */
export default defineConfig({
  testDir: "tests/e2e",
  outputDir: "test-results",
  fullyParallel: true,
  forbidOnly: !!process.env["CI"],
  workers: process.env["CI"] ? 2 : 1,
  reporter: process.env["CI"] ? [["github"], ["list"]] : "list",
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: "off" },
  webServer: {
    command: "node tests/e2e/server.js",
    url: `http://127.0.0.1:${PORT}/tests/e2e/harness.html`,
    env: { PORT: String(PORT) },
    reuseExistingServer: !process.env["CI"],
  },
  projects: [
    { name: "mobile", use: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true } },
    { name: "tablet", use: { viewport: { width: 820, height: 1180 }, deviceScaleFactor: 2, hasTouch: true } },
    { name: "desktop", use: { viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 } },
  ],
});
