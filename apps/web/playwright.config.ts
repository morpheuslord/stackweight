import { defineConfig, devices } from "@playwright/test";

/**
 * Two ways to run the end-to-end tests:
 *
 * - Mock mode (default): `next start` with NEXT_PUBLIC_STACKWEIGHT_MOCK=1, no API needed.
 *   Projects `chromium` and `screenshots`; `pnpm screenshots` refreshes docs/screenshots.
 * - Against a running stack: set STACKWEIGHT_E2E_BASE_URL (for example the compose stack
 *   behind Caddy) and run the `stack` project. tools/ci/compose-e2e.sh does this; see
 *   tests/e2e/support/stack.ts for the other variables.
 */
const PORT = 3210;
const STACK_URL = process.env.STACKWEIGHT_E2E_BASE_URL;
const browser = { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } };

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  // A busy machine draws a diagram or a chart in more than the default five seconds.
  expect: { timeout: 15_000 },
  use: {
    baseURL: STACK_URL ?? `http://localhost:${String(PORT)}`,
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 900 },
    // Caddy serves localhost with a certificate from its own local authority.
    ignoreHTTPSErrors: Boolean(STACK_URL),
  },
  projects: STACK_URL
    ? [
        {
          name: "stack",
          use: browser,
          testMatch: /(stack-smoke|rbac|history-live)\.spec\.ts/,
          timeout: 120_000,
        },
      ]
    : [
        {
          name: "chromium",
          use: browser,
          testIgnore: /(screenshots|stack-smoke|history-live)\.spec\.ts/,
        },
        {
          name: "screenshots",
          use: browser,
          testMatch: /screenshots\.spec\.ts/,
        },
      ],
  globalSetup: STACK_URL ? "./tests/e2e/support/stack-setup.ts" : undefined,
  webServer: STACK_URL
    ? undefined
    : {
        command: `pnpm build && pnpm start -p ${String(PORT)}`,
        url: `http://localhost:${String(PORT)}/sign-in`,
        reuseExistingServer: !process.env.CI,
        timeout: 240_000,
        env: { NEXT_PUBLIC_STACKWEIGHT_MOCK: "1", NEXT_TELEMETRY_DISABLED: "1" },
      },
});
