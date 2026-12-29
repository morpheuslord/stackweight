import { expect, test, type Locator } from "@playwright/test";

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
  await page.getByRole("radio", { name: "Flow", exact: true }).click();
  await expect(page.locator(".react-flow__node-group")).toHaveCount(0);
  await expect(page.locator('.react-flow__node[data-id="aws_db_instance.main"]')).toBeVisible();

  // Arrow keys move the choice, like any radio group.
  await page.getByRole("radio", { name: "Flow", exact: true }).press("ArrowRight");
  await expect(page.getByRole("radio", { name: "Load flow" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await page.getByRole("radio", { name: "Load flow" }).press("ArrowRight");
  await expect(page.getByRole("radio", { name: "Over time" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await page.getByRole("radio", { name: "Over time" }).press("ArrowRight");
  await expect(page.getByRole("radio", { name: "Requests" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await page.getByRole("radio", { name: "Requests" }).press("ArrowRight");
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

test("Load flow draws traffic from entry to output and traces one driver", async ({ page }) => {
  await page.getByRole("radio", { name: "Load flow" }).click();
  const node = (id: string) => page.locator(`.react-flow__node[data-id="${id}"]`);
  await expect(page.getByText(/Traffic enters on the left/)).toBeVisible();

  // Entries on the left, then the services the definition names, then the outputs.
  const entry = node("driver:messages_per_user");
  await expect(entry).toBeVisible();
  const entryBox = await entry.boundingBox();
  const lbBox = await node("aws_lb.public").boundingBox();
  const dbBox = await node("aws_db_instance.main").boundingBox();
  expect(entryBox && lbBox && dbBox).toBeTruthy();
  if (!entryBox || !lbBox || !dbBox) return;
  expect(entryBox.x).toBeLessThan(lbBox.x);
  expect(lbBox.x).toBeLessThan(dbBox.x);

  // Load is visible on every node: utilisation where there is a capacity, else a share.
  await expect(node("aws_lb.public")).toContainText(/of traffic · 1,500\/s/);
  await expect(page.getByLabel("Most load, bottleneck rank 1")).toBeVisible();
  await expect(page.getByText("Not on a traffic path")).toBeVisible();
  await expect(page.locator(".react-flow__edge").first()).toBeAttached();

  // Trace one driver from the legend: only its path stays in full.
  await page.getByRole("radio", { name: "messages_per_user" }).click();
  await expect(node("aws_cloudfront_distribution.media").locator("[data-dim]")).toHaveCount(1);
  await expect(node("aws_nat_gateway.main").locator("[data-dim]")).toHaveCount(0);
  await page.getByRole("radio", { name: "All traffic" }).click();
  await expect(node("aws_cloudfront_distribution.media").locator("[data-dim]")).toHaveCount(0);

  // By keyboard: Enter on an entry traces it, Escape clears; Enter on a resource opens it.
  await entry.focus();
  await page.keyboard.press("Enter");
  await expect(entry.locator("[data-traced]")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(entry.locator("[data-traced]")).toHaveCount(0);
  await entry.focus();
  await page.keyboard.press("ArrowRight");
  await expect(node("aws_lb.public")).toBeFocused();
  await page.keyboard.press("Enter");
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByRole("heading", { level: 2 })).toBeFocused();

  await page.getByRole("radio", { name: "Network" }).click();
});

test("the Security lens frames what is open and should not be", async ({ page }) => {
  await page.goto(`${WORKSPACE}?lens=security`);
  const node = page.locator("[data-size]", { hasText: "api-1" });
  await expect(node).toContainText("open, port 22");
  const mark = node.getByLabel("Open, and should not be");
  const red = await mark.evaluate((e) => getComputedStyle(e).color);
  await expect(node).toHaveCSS("border-top-color", red);
});

test("the Load lens shows each resource's share of traffic when it has no capacity", async ({
  page,
}) => {
  const lb = page.locator('.react-flow__node[data-id="aws_lb.public"]');
  await expect(lb).toContainText("15% · 1,500/s");
  await expect(lb).not.toContainText("no cap.");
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

test("an estimate update keeps every node drawn and the viewport where it was", async ({
  page,
}) => {
  const resources = page.locator(".react-flow__node-resource");
  const count = await resources.count();
  expect(count).toBeGreaterThan(5);
  const viewport = page.locator(".react-flow__viewport");
  const slider = page.locator('input[type="range"]').first();
  const nudge = async () => {
    const total = await page.getByTestId("monthly-total").innerText();
    await slider.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByTestId("monthly-total")).not.toHaveText(total);
    await expect(resources).toHaveCount(count);
    for (const n of await resources.all()) await expect(n).toBeVisible();
    await expect(page.locator(".react-flow__edge").first()).toBeVisible();
  };
  for (const mode of ["Network", "Flow"]) {
    await page.getByRole("radio", { name: mode, exact: true }).click();
    await nudge();
    // Zoom in, then the next edits must leave the zoom alone.
    await page.mouse.move(800, 450);
    await page.mouse.wheel(0, -300);
    await expect.poll(async () => viewport.getAttribute("style")).not.toContain("scale(0.8)");
    const before = await viewport.getAttribute("style");
    await nudge();
    await nudge();
    expect(await viewport.getAttribute("style")).toBe(before);
  }
});

test.describe("outside services", () => {
  const SHOP = "/atlas-team/p/storefront/scans/scan_s4";

  test("draws every platform, the clients and the paths between them", async ({ page }) => {
    await page.goto(SHOP);
    await expect(page.getByTestId("monthly-total")).toHaveText(/^\$1,54/);
    for (const id of ["vercel_project.web", "cloudflare_zone.shop", "supabase_project.main"])
      await expect(page.locator(`.react-flow__node[data-id="${id}"]`)).toHaveCount(1);
    await expect(page.locator(".react-flow__node-external")).toHaveCount(1);
  });

  test("the Access lens says who can reach the balancer", async ({ page }) => {
    await page.goto(SHOP);
    await page.getByRole("button", { name: "Access", exact: true }).click();
    const balancer = page.locator('.react-flow__node[data-id="aws_lb.api"]');
    await expect(balancer).toContainText(/Cloudflare/i);
  });

  test("the Requests view draws a request step by step", async ({ page }) => {
    await page.goto(SHOP);
    await page.getByRole("radio", { name: "Requests" }).click();
    await page
      .getByRole("navigation", { name: "Requests" })
      .getByRole("button", { name: /Open page/ })
      .click();
    const drawing = page.getByRole("article", { name: "Open page request" });
    await expect(drawing.getByText(/85 ms from arrival to reply/)).toBeVisible();
  });

  for (const width of [1280, 1440]) {
    test(`nothing overlaps at ${String(width)} pixels wide`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(SHOP);
      const lenses = page.getByRole("group", { name: "Lenses" });
      await expect(lenses).toBeInViewport({ ratio: 1 });
      const box = async (l: Locator) => {
        const b = await l.boundingBox();
        if (!b) throw new Error("not drawn");
        return b;
      };
      const sideways = await page.evaluate(() => {
        const d = document.documentElement;
        return d.scrollWidth - d.clientWidth;
      });
      expect(sideways).toBeLessThanOrEqual(0);

      // The controls sit beside each other or wrap; none covers another.
      const canvas = await box(page.getByRole("region", { name: /Infrastructure diagram/ }));
      const parts = await Promise.all(
        [
          page.getByRole("search"),
          page.getByRole("radiogroup", { name: "Diagram view" }),
          page.getByRole("switch", { name: "Combine" }),
          page.getByRole("button", { name: /^Zoom \d+%/ }),
        ].map(box),
      );
      for (const [i, a] of parts.entries()) {
        expect(a.x + a.width).toBeLessThanOrEqual(canvas.x + canvas.width);
        for (const b of parts.slice(i + 1)) {
          const apart =
            a.x + a.width <= b.x ||
            b.x + b.width <= a.x ||
            a.y + a.height <= b.y ||
            b.y + b.height <= a.y;
          expect(apart).toBe(true);
        }
      }

      await page.getByRole("radio", { name: "Requests" }).click();
      const toolbar = await box(page.getByTestId("diagram-toolbar"));
      const list = await box(page.getByRole("navigation", { name: "Requests" }));
      expect(toolbar.y + toolbar.height).toBeLessThanOrEqual(list.y);
      const drawing = page.getByRole("article", { name: /request$/ });
      const cut = await drawing.evaluate((el) => {
        const s = el.parentElement;
        return s ? s.scrollWidth - s.clientWidth : 0;
      });
      if (width >= 1440) expect(cut).toBeLessThanOrEqual(0);
      // No name in the drawing runs into the time axis next to it.
      const spills = await drawing
        .locator("tbody th")
        .evaluateAll((cells) => cells.filter((c) => c.scrollWidth > c.clientWidth + 1).length);
      expect(spills).toBe(0);
    });
  }
});
