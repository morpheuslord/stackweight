import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** What a page must not do at any size: hide a column, cover a figure, ask for a fine finger. */
const PROJECT = "/atlas-team/p/dating-app";

const settled = async (page: Page, path: string) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(path);
  await page.waitForLoadState("networkidle");
};

for (const [path, table] of [
  ["/atlas-team/projects", "Projects in atlas-team"],
  [`${PROJECT}/access`, "Agent keys"],
  [`${PROJECT}/agent`, "Agent keys"],
  [`${PROJECT}/benchmarks`, "Benchmark entries"],
] as const)
  test(`every column of ${table} on ${path} shows on a desktop`, async ({ page }) => {
    await settled(page, path);
    const hidden = () =>
      page.locator("main table").evaluateAll((all) =>
        all.map((t) => {
          const box = t.parentElement;
          return box ? box.scrollWidth - box.clientWidth : 0;
        }),
      );
    await expect(page.locator("main table").first()).toBeVisible();
    expect(Math.max(...(await hidden()))).toBeLessThanOrEqual(1);
  });

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1280, height: 720 },
  { width: 1920, height: 1080 },
])
  test(`the drawing beside the sign-in leaves the readout free at ${String(viewport.width)} by ${String(viewport.height)}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    await settled(page, "/sign-in");
    const readout = await page.getByText("$1,184").boundingBox();
    const drawing = page.getByRole("img", { name: /^A stack drawn as four slabs/ });
    if (!(await drawing.isVisible())) return;
    const box = await drawing.boundingBox();
    expect(box?.y ?? 0).toBeGreaterThanOrEqual((readout?.y ?? 0) + (readout?.height ?? 0));
  });

test("the map says what a link carries in plain words", async ({ page }) => {
  await settled(page, "/atlas-team/p/scaling-shop/scans/scan_scaling-shop");
  await expect(page.locator("[data-rack]").first()).toBeVisible();
  const labels = page.locator(".react-flow__edgelabel-renderer");
  await expect(labels).toContainText("DB reads/s");
  await expect(labels).toContainText("MB/s out");
  expect(await labels.innerText()).not.toMatch(/[a-z]_[a-z]/);
});

test("a page that does not exist leads home, whatever the organisation is called", async ({
  page,
}) => {
  await page.goto("/no-such-page");
  await expect(page.getByRole("link", { name: "Go to projects" })).toHaveAttribute("href", "/");
});

test("the role is named with its article", async ({ page }) => {
  await page.goto("/atlas-team/p/storefront");
  await expect(page.getByText("You are an editor.")).toBeVisible();
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  for (const path of ["/admin", "/atlas-team/audit", PROJECT, `${PROJECT}/scans`, "/sign-in"])
    test(`${path} passes axe and takes a tap of 24 px`, async ({ page }) => {
      await settled(page, path);
      const { violations } = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(violations.map((v) => `${v.id}: ${String(v.nodes[0]?.target)}`)).toEqual([]);
      const small = await page.evaluate(() => {
        const found: string[] = [];
        for (const el of document.querySelectorAll<HTMLElement>("main button, main a[href]")) {
          if (!el.checkVisibility() || el.closest("p, .sr-only")) continue;
          el.scrollIntoView({ block: "center" });
          const r = el.getBoundingClientRect();
          const y = r.top + r.height / 2;
          const x = r.left + r.width / 2;
          const takes = (dy: number) => {
            const at = document.elementFromPoint(x, y + dy);
            // A neighbour within reach is a target of its own.
            return !at || el.contains(at) || at.closest("button, a[href], label") !== null;
          };
          if (!takes(-11) || !takes(11)) found.push(el.textContent.trim() || el.outerHTML);
        }
        return found;
      });
      expect(small).toEqual([]);
    });

  test("the tab you are on is in view", async ({ page }) => {
    await settled(page, `${PROJECT}/settings`);
    const on = page.getByRole("navigation", { name: "Project" }).getByRole("link", {
      name: "Settings",
    });
    await expect(on).toBeInViewport({ ratio: 1 });
  });

  test("the drivers of a definition say their kind and rate", async ({ page }) => {
    await settled(page, `${PROJECT}/definitions`);
    const kind = await page.getByLabel("messages_per_user kind").boundingBox();
    expect(kind?.width ?? 0).toBeGreaterThan(75);
    await expect(page.getByText("per users, every second").first()).toBeVisible();
  });

  test("a changed resource has its price above what changed, right of its name", async ({
    page,
  }) => {
    await settled(page, `${PROJECT}/compare?from=14&to=21&tab=resources`);
    const row = page.locator(".hx-res").filter({ hasText: "aws_elasticache_cluster.sessions" });
    const [name, now, change] = await Promise.all(
      [row.locator(".t"), row.locator(".now"), row.locator(".diff")].map((l) => l.boundingBox()),
    );
    expect(now?.x ?? 0).toBeGreaterThan((name?.x ?? 0) + (name?.width ?? 0));
    expect(now?.y ?? 0).toBeLessThan(change?.y ?? 0);
  });
});

test.describe("on the smallest phone", () => {
  test.use({ viewport: { width: 320, height: 640 }, hasTouch: true, isMobile: true });

  for (const path of [
    `${PROJECT}/scans/scan_14`,
    `${PROJECT}/coverage`,
    `${PROJECT}/compare?from=14&to=21`,
    "/atlas-team/settings",
    "/admin",
  ])
    test(`${path} keeps every control inside the page`, async ({ page }) => {
      await settled(page, path);
      const out = await page.evaluate(() => {
        const width = document.documentElement.clientWidth;
        const names = [...document.querySelectorAll<HTMLElement>("main button, main p, main input")]
          .filter((el) => el.checkVisibility() && !el.closest(".react-flow, .sr-only"))
          .filter((el) => {
            for (let a = el.parentElement; a; a = a.parentElement)
              if (/auto|scroll/.test(getComputedStyle(a).overflowX)) return false;
            const r = el.getBoundingClientRect();
            return r.width > 1 && r.right > width + 1;
          })
          .map((el) => el.textContent.trim().slice(0, 40));
        return { names, wider: document.documentElement.scrollWidth - width };
      });
      expect(out).toEqual({ names: [], wider: 0 });
    });
});
