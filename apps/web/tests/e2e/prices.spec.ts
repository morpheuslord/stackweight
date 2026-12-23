import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

async function noSeriousViolations(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
    .analyze();
  const serious = result.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical",
  );
  expect(serious, JSON.stringify(serious.map((v) => ({ id: v.id, n: v.nodes.length })))).toEqual(
    [],
  );
}

for (const theme of ["light", "dark"] as const) {
  test(`the Prices page shows pulls, coverage and a search (${theme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: theme });
    await page.goto("/admin");
    const aws = page.getByRole("article", { name: "AWS prices" });
    await expect(aws).toContainText("8,712,406");
    await expect(aws).toContainText("AWS Price List bulk files");
    await expect(page.getByTestId("next-pull")).toContainText("Next scheduled pull");
    await expect(
      page.getByRole("table", { name: "AWS regions in the active snapshot" }),
    ).toContainText("ap-south-1");

    const form = page.getByRole("form", { name: "Search prices" });
    await form.getByLabel("Region").fill("ap-south-1");
    await form.getByLabel("Text in an attribute").fill("NatGateway-Bytes");
    await form.getByRole("button", { name: "Search" }).click();
    const found = page.getByRole("table", { name: "Price rows found" });
    await expect(found.getByTestId("price-row")).toHaveCount(1);
    await expect(found).toContainText("NATB5V3T8Q2K7N9E.JRTCKXETXF");
    await expect(found).toContainText("$0.056");
    await noSeriousViolations(page);
  });
}

test("a line item's Price used opens its row on the Prices page", async ({ page }) => {
  await page.goto(WORKSPACE);
  await expect(page.getByTestId("monthly-total")).toHaveText(/^\$897/);
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await inspector.getByRole("tab", { name: "Cost" }).click();
  await inspector.getByText("Price used").first().click();
  await expect(inspector.getByText(/per Hrs/).first()).toBeVisible();
  await expect(inspector.getByText("db.t3.medium", { exact: false }).first()).toBeVisible();
  await noSeriousViolations(page);
  await inspector.getByRole("link", { name: "Open in Prices" }).first().click();
  await expect(page).toHaveURL(/\/admin\?tab=prices&provider=aws&sku=/);
  const found = page.getByRole("table", { name: "Price rows found" });
  await expect(found.getByTestId("price-row")).toHaveCount(1);
  await expect(found).toContainText("PostgreSQL");
});
