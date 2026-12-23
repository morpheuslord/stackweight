import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

test.beforeEach(async ({ page }) => {
  await page.goto(WORKSPACE);
  await expect(page.getByTestId("monthly-total")).toHaveText(/^\$897/);
});

test("the inspector sums up the whole stack for the active view", async ({ page }) => {
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByRole("heading", { level: 2, name: "db primary" })).toBeVisible();
  await expect(inspector.getByTestId("resource-summary")).toContainText("A database (RDS");

  await inspector.getByRole("tab", { name: "Whole stack" }).click();
  await expect(
    inspector.getByRole("heading", { level: 2, name: "Load across the stack" }),
  ).toBeVisible();
  await expect(inspector.getByTestId("summary-lead-Load")).toContainText(
    "requests a second enter the stack",
  );

  const views = [
    ["Cost", /a month/],
    ["Bottlenecks", /runs out of writes per second first/],
    ["Division", /Most of the cost sits in/],
  ] as const;
  for (const [lens, lead] of views) {
    await page.getByRole("button", { name: lens, exact: true }).click();
    await expect(
      inspector.getByRole("heading", { level: 2, name: `${lens} across the stack` }),
    ).toBeVisible();
    await expect(inspector.getByTestId(`summary-lead-${lens}`)).toContainText(lead);
  }

  // A name in the text selects that resource and shows it.
  await page.getByRole("button", { name: "Load", exact: true }).click();
  await inspector.getByRole("button", { name: "api-1" }).first().click();
  await expect(inspector.getByRole("heading", { level: 2, name: "api-1" })).toBeVisible();

  // With nothing selected the summary is all the inspector shows.
  await inspector.getByRole("button", { name: "Close the inspector" }).click();
  await expect(
    inspector.getByRole("heading", { level: 2, name: "Load across the stack" }),
  ).toBeVisible();
  await expect(inspector.getByRole("tab", { name: "Whole stack" })).toHaveCount(0);
});

test("the summary follows the estimate as the drivers change", async ({ page }) => {
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await inspector.getByRole("tab", { name: "Whole stack" }).click();
  const lead = inspector.getByTestId("summary-lead-Load");
  const before = await lead.innerText();
  await page.locator('input[type="range"]').first().focus();
  await page.keyboard.press("ArrowRight");
  await expect(lead).not.toHaveText(before);
});

for (const theme of ["light", "dark"] as const) {
  test(`the whole-stack summary has no serious axe violations (${theme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: theme });
    await page.goto(WORKSPACE);
    const inspector = page.getByRole("complementary", { name: "Inspector" });
    await inspector.getByRole("tab", { name: "Whole stack" }).click();
    // Every view at once: one summary section each (the Explain panel has its own heading).
    await page.getByRole("switch", { name: "Combine" }).click();
    for (const lens of ["Cost", "Bottlenecks", "Division"])
      await page.getByRole("button", { name: lens, exact: true }).click();
    await expect(inspector.locator('section[aria-label$=" summary"]')).toHaveCount(4);
    for (const d of await inspector.locator("details").all()) await d.locator("summary").click();
    const result = await new AxeBuilder({ page })
      .include('[aria-label="Inspector"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
      .analyze();
    const serious = result.violations.filter(
      (v) => v.impact === "serious" || v.impact === "critical",
    );
    expect(serious.map((v) => v.id)).toEqual([]);
  });
}
