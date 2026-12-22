import { expect, test } from "@playwright/test";

const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

test.beforeEach(async ({ page }) => {
  await page.goto(WORKSPACE);
  await expect(page.getByTestId("monthly-total")).toHaveText(/^\$897/);
  await expect(page.locator(".react-flow__node-resource").first()).toBeVisible();
});

test("expand and collapse a zone", async ({ page }) => {
  await page.getByRole("button", { name: "Collapse az a" }).click();
  await expect(page.getByRole("button", { name: /Expand az a, \d+ resources/ })).toBeVisible();
  await expect(page.locator('.react-flow__node[data-id="aws_instance.api[0]"]')).toHaveCount(0);
  await page.getByRole("button", { name: /Expand az a/ }).click();
  await expect(page.locator('.react-flow__node[data-id="aws_instance.api[0]"]')).toBeVisible();
});

test("search focuses and selects a resource", async ({ page }) => {
  await page.getByLabel("Find a resource").fill("nat-a");
  await page.getByLabel("Find a resource").press("Enter");
  await expect(page.getByRole("heading", { name: "nat-a" })).toBeVisible();
  await expect(page.locator('.react-flow__node[data-id="aws_nat_gateway.main"]')).toBeFocused();
});

test("arrow keys move selection, Enter opens inspector", async ({ page }) => {
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await page.locator('.react-flow__node[data-id="aws_db_instance.main"]').focus();
  await page.keyboard.press("ArrowLeft");
  await expect(inspector.getByRole("heading", { name: "db primary" })).toHaveCount(0);
  await page.keyboard.press("Enter");
  await expect(inspector.getByRole("heading", { level: 2 })).toBeFocused();
});

test("lenses switch and combine", async ({ page }) => {
  await page.getByRole("button", { name: "Cost", exact: true }).click();
  await expect(page.getByRole("button", { name: "Cost", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.getByRole("switch", { name: "Combine" }).click();
  await page.getByRole("button", { name: "Bottlenecks" }).click();
  await expect(page.getByRole("button", { name: "Bottlenecks" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByText("#1", { exact: true })).toBeVisible();
});
