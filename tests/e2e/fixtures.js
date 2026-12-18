// @ts-check
import { mkdir, writeFile } from "node:fs/promises";

import { test as base } from "@playwright/test";

import { COVERAGE_DIR } from "../../scripts/e2e-coverage.js";

export const test = base.extend({
  page: async ({ page }, use, testInfo) => {
    await page.coverage.startJSCoverage({ resetOnNavigation: false });
    await use(page);
    const entries = (await page.coverage.stopJSCoverage()).filter((entry) => entry.url.includes("/custom_components/"));
    await mkdir(COVERAGE_DIR, { recursive: true });
    await writeFile(`${COVERAGE_DIR}/${testInfo.testId}-${testInfo.retry}.json`, JSON.stringify(entries));
  },
});

export { expect } from "@playwright/test";
