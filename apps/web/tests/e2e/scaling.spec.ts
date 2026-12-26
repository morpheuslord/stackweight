import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** What scales, on every map and through a day of load: look, keyboard, motion and phone. */
const SHOP = "/atlas-team/p/scaling-shop/scans/scan_scaling-shop";
const FLEET = "/atlas-team/p/scaling-fleet/scans/scan_scaling-fleet";
const KINDS = "/atlas-team/p/scaling-kinds/scans/scan_scaling-kinds";
const PROJECT = "/atlas-team/p/dating-app";
/** The group of servers when it grows, is at its most, and shrinks. */
const MOMENTS = { growing: 15.63, "at its most": 18.6, shrinking: 21.3 };

const strip = (page: Page) => page.getByRole("slider", { name: "Moment of the load" });
const view = (page: Page, name: string) => page.getByRole("radio", { name, exact: true });

async function open(page: Page, path = SHOP) {
  await page.goto(path);
  await expect(page.locator("[data-rack]").first()).toBeVisible();
}

async function goTo(page: Page, hour: number) {
  const box = await strip(page).boundingBox();
  if (!box) throw new Error("no time bar");
  await strip(page).click({ position: { x: (box.width * hour) / 24, y: 20 } });
}

async function noViolations(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const serious = result.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical",
  );
  expect(serious.map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.target.join(" ")) }))).toEqual(
    [],
  );
}

for (const colorScheme of ["light", "dark"] as const)
  test.describe(colorScheme, () => {
    test.use({ colorScheme, contextOptions: { reducedMotion: "reduce" } });

    test("every map passes axe at rest and while parts scale", async ({ page }) => {
      test.setTimeout(150_000);
      await open(page);
      await noViolations(page);
      for (const hour of Object.values(MOMENTS)) {
        await goTo(page, hour);
        await noViolations(page);
      }
      for (const name of ["Flow", "Load flow", "Flat", "Over time"]) {
        await view(page, name).click();
        await expect(view(page, name)).toHaveAttribute("aria-checked", "true");
        await page.waitForTimeout(600);
        await noViolations(page);
      }
    });

    test("machines, Jobs, units and plans show the same signs", async ({ page }) => {
      await open(page, KINDS);
      await noViolations(page);
      await goTo(page, 12.53);
      const at = (id: string) =>
        page.locator(`.react-flow__node[data-id="${id}"]`).getByRole("img").first();
      await expect(at("aws_ecs_service.web")).toHaveAccessibleName(/1 waiting for a place/);
      await expect(at("aws_autoscaling_group.hosts")).toHaveAccessibleName(/1 starting/);
      await expect(at("kubernetes.kubernetes_scaled_job.shop/reports")).toHaveAccessibleName(
        /Jobs?, .*fewest 0, most 20/,
      );
      await expect(at("azurerm_eventhub_namespace.clicks")).toHaveAccessibleName(
        /3 throughput units/,
      );
      await expect(at("azurerm_service_plan.site")).toHaveAccessibleName(/fewest 1, most 6/);
      await noViolations(page);
    });

    test("comparisons and deployments show the same signs", async ({ page }) => {
      await page.goto(`${PROJECT}/compare?from=21&to=22`);
      const changed = page.getByRole("region", { name: "What scales differently" });
      await expect(changed.getByText("most 8 to 12 pods")).toBeVisible();
      await expect(changed.getByText("up to $98 more a month at its most")).toBeVisible();
      await noViolations(page);
      await page.goto(`${PROJECT}/compare?from=21&to=22&tab=diagram`);
      await expect(page.locator(".hx-node.racked")).toHaveCount(1);
      await page.goto(`${PROJECT}/deployments`);
      await expect(page.getByRole("img", { name: /^feed: 2 pods/ })).toBeVisible();
    });
  });

test.describe("through a day", () => {
  test.use({ contextOptions: { reducedMotion: "reduce" } });

  test("a group grows, reaches its most and shrinks again", async ({ page }) => {
    await open(page);
    const api = page
      .locator('.react-flow__node[data-id="aws_autoscaling_group.api"]')
      .getByRole("img", { name: /^api: / });
    await expect(api).toHaveAccessibleName(/2 instances, 6 more by the peak, the most it may have/);
    await goTo(page, MOMENTS["at its most"]);
    await expect(api).toHaveAccessibleName(/8 instances, the most it may have/);
    await expect(api).toHaveAttribute("data-full", "true");
    await page.getByRole("button", { name: "At rest" }).click();
    await expect(api).toHaveAccessibleName(/2 instances/);
  });

  test("a group whose scaling carries the peak is not in red at rest", async ({ page }) => {
    await open(page);
    const node = page.locator('.react-flow__node[data-id="aws_autoscaling_group.api"]');
    await expect(node.getByText("53%")).toBeVisible();
    await node.click();
    await expect(page.getByText("Peak load, with 8 instances")).toBeVisible();
    await expect(page.getByTestId("peak-at-start")).toHaveText("With the 2 it starts with210%");
    await view(page, "Flat").click();
    await expect(
      page.getByRole("meter", { name: /^api utilisation at peak, with the 8 instances/ }),
    ).toBeVisible();
  });

  test("a folded network shows what scales inside it", async ({ page }) => {
    await open(page);
    await page
      .getByRole("button", { name: "Collapse aws_vpc.main", exact: true })
      .dispatchEvent("click");
    const box = page.getByRole("button", { name: /^Expand aws_vpc\.main/ });
    await expect(box).toHaveAccessibleName(/2 parts scale: 4 instances, 9 more by the peak/);
    await goTo(page, MOMENTS.growing);
    await expect(box).toHaveAccessibleName(/2 parts scale: 9 instances, 1 starting/);
    await expect(box.locator(".rk-tag.up")).toHaveText("+1");
    await noViolations(page);
    await box.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.locator('.react-flow__node[data-id="aws_autoscaling_group.api"]'),
    ).toBeVisible();
  });

  test("works from the keyboard, and every view keeps the moment", async ({ page }) => {
    await open(page);
    await strip(page).focus();
    for (let i = 0; i < 6; i += 1) await page.keyboard.press("ArrowRight");
    const said = await strip(page).getAttribute("aria-valuetext");
    expect(said).toMatch(/^\d\d:\d\d\. .+ \d+ to \d+/);
    await view(page, "Load flow").click();
    await expect(strip(page)).toHaveAttribute("aria-valuetext", said ?? "");
    await view(page, "Over time").click();
    await expect(page.getByRole("region", { name: "What scales, and when" })).toBeVisible();
    await expect(strip(page).first()).toHaveAttribute("aria-valuetext", said ?? "");
    await strip(page).first().focus();
    await page.keyboard.press("Escape");
    await expect(strip(page).first()).toHaveAttribute("aria-valuetext", "At rest");
  });

  test("nothing moves by itself for people who ask for less motion", async ({ page }) => {
    await open(page);
    // Pods start at 15:31 and nodes with them.
    await goTo(page, MOMENTS.growing);
    const moving = await page.evaluate(() =>
      document
        .getAnimations()
        .filter((a) => a.playState === "running" && a.effect?.getTiming().iterations === Infinity)
        .map((a) => (a as CSSAnimation).animationName),
    );
    expect(moving.filter((n) => n.startsWith("rk-"))).toEqual([]);
  });

  test("two hundred parts change without a slow step", async ({ page }) => {
    test.setTimeout(90_000);
    await open(page, FLEET);
    await strip(page).focus();
    const took = await page.evaluate(async () => {
      const slider = document.querySelector<HTMLElement>(".tb-strip");
      const all: number[] = [];
      for (let i = 0; i < 8; i += 1) {
        const from = performance.now();
        slider?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
        await new Promise((done) => requestAnimationFrame(() => setTimeout(done)));
        all.push(performance.now() - from);
      }
      return all.sort((a, b) => a - b)[4] ?? 0;
    });
    expect(took).toBeLessThan(1000);
  });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, contextOptions: { reducedMotion: "reduce" } });

  test("the maps, the time and the list fit", async ({ page }) => {
    await open(page);
    await strip(page).scrollIntoViewIfNeeded();
    await strip(page).focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("status").filter({ hasText: "receipts" })).toBeVisible();
    await page.getByText("Signs of scaling").click();
    await expect(page.getByText("no place yet").locator("visible=true")).toBeVisible();
    // The switch of the views stays free of what floats over the load flow.
    await view(page, "Load flow").click();
    await view(page, "Over time").click();
    await expect(page.getByRole("region", { name: "What scales, and when" })).toBeVisible();
    const over = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(over).toBeLessThanOrEqual(0);
    await noViolations(page);
  });

  for (const scan of [`${PROJECT}/scans/scan_14`, SHOP]) {
    test(`the drivers to trace fit and leave the flow free, ${scan}`, async ({ page }) => {
      await page.goto(scan);
      await view(page, "Load flow").click();
      const trace = page.getByRole("radiogroup", { name: "Trace" });
      await expect(trace).toBeVisible();
      for (const part of [trace, ...(await trace.getByRole("radio").all())]) {
        const box = await part.boundingBox();
        if (!box) throw new Error("a control without a place");
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(390);
      }
      const entry = page.locator(".react-flow__node-lfDriver").first();
      await expect
        .poll(async () => {
          const [row, node] = [await trace.boundingBox(), await entry.boundingBox()];
          return row && node ? node.y - (row.y + row.height) : -1;
        })
        .toBeGreaterThanOrEqual(0);
    });
  }
});
