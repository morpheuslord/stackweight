import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const PAGES = [
  "/sign-in",
  "/sign-in/totp",
  "/forgot-password",
  "/reset-password?token=reset-mock-token",
  "/atlas-team/projects",
  "/atlas-team/p/dating-app",
  "/atlas-team/p/dating-app/scans/scan_14",
  "/atlas-team/p/storefront/scans/scan_s4",
  "/atlas-team/p/dating-app/scans",
  "/atlas-team/p/dating-app/scans/scan_12/files",
  "/atlas-team/p/dating-app/scans/scan_14/files",
  "/atlas-team/p/dating-app/definitions",
  "/atlas-team/p/dating-app/settings",
  "/atlas-team/p/dating-app/benchmarks",
  "/atlas-team/p/dating-app/coverage",
  "/atlas-team/p/dating-app/access",
  "/atlas-team/settings",
  "/atlas-team/teams",
  "/atlas-team/invitations",
  "/atlas-team/audit",
  "/account",
  "/admin",
];

for (const path of PAGES) {
  for (const theme of ["light", "dark"] as const) {
    test(`no serious or critical axe violations on ${path} (${theme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: theme });
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const result = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
      const serious = result.violations.filter(
        (v) => v.impact === "serious" || v.impact === "critical",
      );
      expect(
        serious,
        JSON.stringify(
          serious.map((v) => ({ id: v.id, nodes: v.nodes.length })),
          null,
          2,
        ),
      ).toEqual([]);
    });
  }
}
