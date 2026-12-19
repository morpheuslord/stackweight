import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests run against `next start` in mock mode, so they need no API. The full
 * set against the compose stack (real server, RBAC by role) comes with the deployment work.
 * `pnpm screenshots` refreshes docs/screenshots for the README.
 */
const PORT = 3210;

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: {
    baseURL: `http://localhost:${String(PORT)}`,
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 900 },
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
      testIgnore: /screenshots\.spec\.ts/,
    },
    {
      name: "screenshots",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
      testMatch: /screenshots\.spec\.ts/,
    },
  ],
  webServer: {
    command: `pnpm build && pnpm start -p ${String(PORT)}`,
    url: `http://localhost:${String(PORT)}/sign-in`,
    reuseExistingServer: !process.env.CI,
    timeout: 240_000,
    env: { NEXT_PUBLIC_STACKWEIGHT_MOCK: "1", NEXT_TELEMETRY_DISABLED: "1" },
  },
});
