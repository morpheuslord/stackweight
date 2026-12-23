import { expect, test, type Locator, type Page } from "@playwright/test";

const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

test.beforeEach(async ({ page }) => {
  await page.goto(WORKSPACE);
  await expect(page.locator(".react-flow__node-resource").first()).toBeVisible();
  await page.getByRole("button", { name: "Show charts" }).click();
  await expect(page.getByRole("region", { name: "Charts" })).toBeVisible();
});

const dock = (page: Page) => page.locator("#charts-body");

/** The boxes of every visible label a chart drew. */
async function labelBoxes(chart: Locator) {
  return chart.locator("svg text").evaluateAll((nodes) =>
    nodes
      .filter((n) => {
        const style = getComputedStyle(n);
        const opacity = Number(n.getAttribute("opacity") ?? n.getAttribute("fill-opacity") ?? 1);
        return (
          (n.textContent || "").trim() !== "" &&
          style.display !== "none" &&
          style.visibility !== "hidden" &&
          opacity > 0
        );
      })
      .map((n) => {
        const r = n.getBoundingClientRect();
        return { text: n.textContent || "", x: r.x, y: r.y, w: r.width, h: r.height };
      })
      .filter((b) => b.w > 0 && b.h > 0),
  );
}

function overlaps(boxes: { text: string; x: number; y: number; w: number; h: number }[]) {
  const out: string[] = [];
  for (let i = 0; i < boxes.length; i++)
    for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i];
      const b = boxes[j];
      if (!a || !b) continue;
      // Two pixels of slack: glyph boxes include line spacing.
      const dx = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      const dy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      if (dx > 2 && dy > 2) out.push(`${a.text} / ${b.text}`);
    }
  return out;
}

test("every chart tab draws a chart or says plainly why not, with no calculation left hanging", async ({
  page,
}) => {
  for (const name of [
    "Overview",
    "Division",
    "Bottlenecks",
    "Cost sunburst",
    "Load sweep",
    "Heatmap",
    "Waterfall",
  ]) {
    await page.getByRole("tab", { name, exact: true }).click();
    await expect(dock(page).getByText("Calculating…")).toHaveCount(0, { timeout: 20_000 });
    const figures = dock(page).locator("figure");
    const notes = dock(page).getByText(/Turn on Compare/);
    await expect(figures.or(notes).first()).toBeVisible();
  }
});

test("in the narrow overview card too, sankey labels keep apart", async ({ page }) => {
  const chart = dock(page).locator("figure").first();
  await expect(chart.locator("svg text").first()).toBeVisible();
  const boxes = await labelBoxes(chart);
  expect(boxes.length).toBeGreaterThan(5);
  expect(overlaps(boxes)).toEqual([]);
});

test("the sankey's labels do not draw over each other and keep their rates", async ({ page }) => {
  await page.getByRole("tab", { name: "Division", exact: true }).click();
  const chart = dock(page).locator("figure").first();
  await expect(chart.locator("svg text").first()).toBeVisible();
  const boxes = await labelBoxes(chart);
  expect(boxes.length).toBeGreaterThan(5);
  expect(overlaps(boxes)).toEqual([]);
  // Each resource label ends with its rate, inside the chart.
  const svg = await chart.locator("svg").first().boundingBox();
  expect(svg).not.toBeNull();
  for (const b of boxes.filter((x) => /\/s$/.test(x.text)))
    expect(b.x + b.w).toBeLessThanOrEqual((svg?.x ?? 0) + (svg?.width ?? 0) + 1);
});

test("capacity per dimension draws a bar per resource and names what it cannot assess", async ({
  page,
}) => {
  await page.getByRole("tab", { name: "Bottlenecks", exact: true }).click();
  const chart = dock(page).locator("figure").first();
  await expect(chart.locator("svg text", { hasText: "db primary · writes/s" })).toBeVisible();
  await expect(chart.locator("svg text", { hasText: "208%" }).first()).toBeVisible();
  await expect(chart.getByText(/No capacity figure, so not assessed:/)).toBeVisible();
  expect(overlaps(await labelBoxes(chart))).toEqual([]);
  await chart.getByRole("button", { name: "Show table" }).click();
  await expect(chart.getByRole("columnheader", { name: "Capacity used at peak" })).toBeVisible();
});

test("the load sweep draws its first points early, then fills in", async ({ page }) => {
  await page.getByRole("tab", { name: "Load sweep", exact: true }).click();
  // An edit is evaluated without a sweep; the charts then ask for one.
  const peak = page.getByLabel("Peak factor");
  await peak.fill("4");
  await peak.press("Enter");
  const refining = dock(page).locator("[data-sweep-refining]");
  // The first, coarse points arrive while the rest are computed.
  await expect(refining).toBeVisible({ timeout: 20_000 });
  await expect(dock(page).locator("figure svg").first()).toBeVisible();
  await expect(refining).toHaveCount(0, { timeout: 20_000 });
  await page.getByRole("tab", { name: "Heatmap", exact: true }).click();
  const heat = dock(page).locator("figure").first();
  await expect(heat.locator("svg text", { hasText: "db primary · writes/s" })).toBeVisible();
});

test("the waterfall compares two scenarios step by step", async ({ page }) => {
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await page.getByRole("menuitemradio", { name: "db.r6g.large" }).click();
  await page.getByRole("tab", { name: "Waterfall", exact: true }).click();
  const chart = dock(page).locator("figure").first();
  await expect(chart.locator("svg text", { hasText: "Baseline" }).first()).toBeVisible();
  expect(overlaps(await labelBoxes(chart))).toEqual([]);
});
