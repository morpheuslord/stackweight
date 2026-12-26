import { expect, test } from "@playwright/test";
import { PAGES } from "./support/pages";

test.use({ viewport: { width: 390, height: 844 } });

for (const path of [...PAGES, "/atlas-team/members"]) {
  test(`${path} does not scroll sideways on a phone`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const wider = () =>
      page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    await expect.poll(wider).toBeLessThanOrEqual(0);
  });
}
