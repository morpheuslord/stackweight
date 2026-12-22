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
  await expect(page.getByLabel("Bottleneck rank 1").first()).toBeVisible();
});

test("opens at a readable zoom with the whole stack in view", async ({ page }) => {
  const zoom = page.getByRole("button", { name: /^Zoom \d+%/ });
  await expect(zoom).toBeVisible();
  const pct = Number((await zoom.innerText()).replace("%", ""));
  expect(pct).toBeGreaterThanOrEqual(80);
  const canvas = page.getByRole("region", { name: /Infrastructure diagram/ });
  const box = await canvas.boundingBox();
  const db = await page.locator('.react-flow__node[data-id="aws_db_instance.main"]').boundingBox();
  expect(box && db).toBeTruthy();
  if (!box || !db) return;
  expect(db.y + db.height).toBeLessThanOrEqual(box.y + box.height);
  expect(db.x + db.width).toBeLessThanOrEqual(box.x + box.width);
});

test("Flow drops the frames, Flat lists the resources, and the choice is remembered", async ({
  page,
}) => {
  await expect(page.locator(".react-flow__node-group").first()).toBeVisible();
  await page.getByRole("radio", { name: "Flow" }).click();
  await expect(page.locator(".react-flow__node-group")).toHaveCount(0);
  await expect(page.locator('.react-flow__node[data-id="aws_db_instance.main"]')).toBeVisible();

  // Arrow keys move the choice, like any radio group.
  await page.getByRole("radio", { name: "Flow" }).press("ArrowRight");
  await expect(page.getByRole("radio", { name: "Flat" })).toHaveAttribute("aria-checked", "true");
  const table = page.getByRole("table", { name: /Resources in this scan/ });
  await expect(table.getByRole("columnheader", { name: /Load at peak/ })).toHaveAttribute(
    "aria-sort",
    "descending",
  );
  await table.getByRole("button", { name: "Monthly" }).click();
  await expect(table.getByRole("columnheader", { name: /Monthly/ })).toHaveAttribute(
    "aria-sort",
    "descending",
  );
  await table.getByRole("button", { name: /^nat-a/ }).click();
  await expect(page.getByRole("heading", { name: "nat-a" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("radio", { name: "Flat" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByRole("table", { name: /Resources in this scan/ })).toBeVisible();
  await page.getByRole("radio", { name: "Network" }).click();
});

test("the charts open from the status bar as a sheet", async ({ page }) => {
  await page.getByRole("button", { name: "Show charts" }).click();
  await expect(page.getByRole("region", { name: "Charts" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await page.getByRole("button", { name: "Hide charts" }).first().click();
  await expect(page.getByRole("region", { name: "Charts" })).toHaveCount(0);
});
