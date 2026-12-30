import { expect, test, type Page } from "@playwright/test";

/**
 * Refreshes docs/assets/screenshots (README and docs) at 1440 by 900, in light and dark.
 * Run with `pnpm screenshots` (mock mode).
 */
const OUT = "../../docs/assets/screenshots";
const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

const PROJECT = "/atlas-team/p/dating-app";
const SHOP = "/atlas-team/p/storefront/scans/scan_s4";
const SCALING = "/atlas-team/p/scaling-shop/scans/scan_scaling-shop";

const shots: { name: string; path: string; ready: (page: Page) => Promise<void> }[] = [
  {
    name: "sign-in",
    path: "/sign-in",
    ready: async (p) => {
      await expect(p.getByRole("heading", { name: "Sign in" })).toBeVisible();
    },
  },
  {
    name: "projects",
    path: "/atlas-team/projects",
    ready: async (p) => {
      await expect(p.getByText("$897").first()).toBeVisible();
    },
  },
  {
    name: "project-home",
    path: "/atlas-team/p/dating-app",
    ready: async (p) => {
      await expect(p.getByRole("heading", { name: "Latest scans" })).toBeVisible();
      await expect(p.getByRole("link", { name: "Add the feed service" })).toBeVisible();
      await p.waitForLoadState("networkidle");
    },
  },
  { name: "history", path: `${PROJECT}/scans`, ready: settled("Add the feed service") },
  {
    name: "compare-price",
    path: `${PROJECT}/compare?from=14&to=21`,
    ready: settled("Edited in the code"),
  },
  {
    name: "compare-diagram",
    path: `${PROJECT}/compare?from=14&to=21&tab=diagram`,
    ready: async (p) => {
      await expect(p.locator(".react-flow__node").first()).toBeVisible();
      await p
        .getByRole("region", { name: "Diagram of the change" })
        .first()
        .scrollIntoViewIfNeeded();
      await p.evaluate(() => {
        window.scrollTo(0, document.body.scrollHeight);
      });
      await p.waitForTimeout(800);
    },
  },
  {
    name: "compare-load",
    path: `${PROJECT}/compare?from=14&to=21&tab=load`,
    ready: async (p) => {
      const tabs = p.getByRole("tab", { name: "Load", exact: true });
      await expect(tabs).toBeVisible();
      await tabs.evaluate((n) => {
        n.scrollIntoView({ block: "start" });
      });
      await p.waitForTimeout(800);
    },
  },
  { name: "branches", path: `${PROJECT}/branches`, ready: settled("cheaper-media") },
  { name: "deployments", path: `${PROJECT}/deployments`, ready: settled("Not part of the live") },
  { name: "request-flow", path: `${PROJECT}/load`, ready: settled("set off") },
  { name: "load-versions", path: `${PROJECT}/load/versions`, ready: settled("The code did") },
  { name: "security-map", path: `${PROJECT}/security`, ready: settled("Fix now") },
  { name: "alerts", path: `${PROJECT}/alerts`, ready: settled("What to watch") },
  { name: "agent", path: `${PROJECT}/agent`, ready: settled("Ways to sign in") },
  {
    name: "workspace-overtime",
    path: WORKSPACE,
    ready: async (p) => {
      await view("Over time")(p);
      await p.getByRole("button", { name: "A day", exact: true }).click();
      await expect(p.getByText(/^It breaks/)).toBeVisible();
      await p.mouse.move(0, 0);
      await p.waitForTimeout(800);
    },
  },
  { name: "workspace-load", path: WORKSPACE, ready: lens("Load") },
  { name: "workspace-cost", path: WORKSPACE, ready: lens("Cost") },
  { name: "workspace-bottlenecks", path: WORKSPACE, ready: lens("Bottlenecks") },
  { name: "workspace-division", path: WORKSPACE, ready: lens("Division") },
  { name: "workspace-flow", path: WORKSPACE, ready: view("Flow") },
  { name: "workspace-loadflow", path: WORKSPACE, ready: view("Load flow") },
  { name: "workspace-flat", path: WORKSPACE, ready: view("Flat") },
  { name: "outside-network", path: SHOP, ready: view("Network") },
  { name: "outside-flow", path: SHOP, ready: view("Flow") },
  { name: "outside-loadflow", path: SHOP, ready: view("Load flow") },
  { name: "outside-access", path: SHOP, ready: lens("Access") },
  { name: "outside-requests", path: SHOP, ready: view("Requests") },
  { name: "workspace-access", path: WORKSPACE, ready: lens("Access") },
  {
    name: "workspace-security",
    path: `${WORKSPACE}?lens=security&node=aws_db_instance.main`,
    ready: lens("Security"),
  },
  { name: "workspace-requests", path: WORKSPACE, ready: view("Requests") },
  { name: "scaling-map", path: SCALING, ready: atHour("Network", 15.63) },
  { name: "scaling-load-flow", path: SCALING, ready: atHour("Load flow", 18.6) },
  { name: "scaling-over-time", path: SCALING, ready: atHour("Over time", 15.63) },
  {
    name: "scaling-compare",
    path: `${PROJECT}/compare?from=21&to=22`,
    ready: async (p) => {
      const changed = p.getByRole("region", { name: "What scales differently" });
      await expect(changed).toBeVisible();
      await changed.scrollIntoViewIfNeeded();
      await p.waitForTimeout(600);
    },
  },
  {
    name: "inspector",
    path: WORKSPACE,
    ready: async (p) => {
      await workspaceReady(p);
      await p.getByLabel("Find a resource").fill("db primary");
      await p.getByLabel("Find a resource").press("Enter");
      await expect(
        p.getByRole("complementary", { name: "Inspector" }).getByRole("heading", { level: 2 }),
      ).toBeVisible();
      await p.mouse.move(0, 0);
      await p.waitForTimeout(500);
    },
  },
  {
    name: "inspector-summary",
    path: WORKSPACE,
    ready: async (p) => {
      await workspaceReady(p);
      const inspector = p.getByRole("complementary", { name: "Inspector" });
      await inspector.getByRole("tab", { name: "Whole stack" }).click();
      await expect(inspector.getByTestId("stack-summary")).toBeVisible();
      await p.mouse.move(0, 0);
      await p.waitForTimeout(400);
    },
  },
  {
    name: "charts",
    path: WORKSPACE,
    ready: async (p) => {
      await workspaceReady(p);
      await p.getByRole("button", { name: "Show charts" }).click();
      await expect(p.locator("#charts-body canvas, #charts-body svg").first()).toBeVisible();
      await p.waitForTimeout(800);
    },
  },
  {
    name: "coverage",
    path: WORKSPACE,
    ready: async (p) => {
      await workspaceReady(p);
      await p.getByRole("button", { name: /items? to review|nothing to review/ }).click();
      await expect(p.getByRole("heading", { name: "Coverage and unknowns" })).toBeVisible();
      await p.waitForTimeout(400);
    },
  },
  {
    name: "definitions",
    path: "/atlas-team/p/dating-app/definitions",
    ready: async (p) => {
      await expect(p.locator(".monaco-editor .view-line").first()).toBeVisible();
      await p.waitForTimeout(600);
    },
  },
  {
    name: "benchmarks",
    path: "/atlas-team/p/dating-app/benchmarks",
    ready: async (p) => {
      await p.waitForLoadState("networkidle");
    },
  },
  {
    name: "access-and-agent-keys",
    path: "/atlas-team/p/dating-app/access",
    ready: async (p) => {
      await expect(p.getByRole("heading", { name: "Agent keys" })).toBeVisible();
    },
  },
  {
    name: "admin",
    path: "/admin",
    ready: async (p) => {
      await p.waitForLoadState("networkidle");
    },
  },
];

/** Shows a page once this text is on it. */
function settled(text: string) {
  return async (page: Page) => {
    await expect(page.getByText(text).first()).toBeVisible();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(400);
  };
}

async function workspaceReady(page: Page) {
  await expect(page.getByTestId("monthly-total")).toHaveText(/^\$(897|1,54)/);
  await expect(page.locator(".react-flow__node-resource").first()).toBeVisible();
  await page.waitForTimeout(600);
}

/** Shows the workspace in one diagram view (Load lens), and puts Network back after. */
function view(name: string) {
  return async (page: Page) => {
    await workspaceReady(page);
    await page.getByRole("radio", { name, exact: true }).click();
    await expect(page.getByRole("radio", { name, exact: true })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await page.mouse.move(0, 0);
    await page.waitForTimeout(800);
  };
}

/** Shows one view of the stack that scales, at an hour of the day that was played. */
function atHour(name: string, hour: number) {
  return async (page: Page) => {
    const strip = page.getByRole("slider", { name: "Moment of the load" }).first();
    await expect(page.locator("[data-rack]").first()).toBeVisible();
    const box = await strip.boundingBox();
    await strip.click({ position: { x: ((box?.width ?? 0) * hour) / 24, y: 20 } });
    await page.getByRole("radio", { name, exact: true }).click();
    if (name === "Over time")
      await page.getByRole("region", { name: "What scales, and when" }).scrollIntoViewIfNeeded();
    await page.mouse.move(0, 0);
    await page.waitForTimeout(900);
  };
}

/** Shows the workspace with one lens on. */
function lens(name: string) {
  return async (page: Page) => {
    await workspaceReady(page);
    const button = page.getByRole("button", { name, exact: true });
    if ((await button.getAttribute("aria-pressed")) !== "true") await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
    await page.mouse.move(0, 0);
    await page.waitForTimeout(500);
  };
}

for (const theme of ["light", "dark"] as const) {
  for (const s of shots) {
    test(`${s.name} (${theme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
      await page.goto(s.path);
      await s.ready(page);
      // Mock answers arrive after a short delay; wait until no loading placeholder is left.
      await expect(page.locator("[role=status] .animate-pulse")).toHaveCount(0);
      await page.screenshot({ path: `${OUT}/${s.name}-${theme}.png`, animations: "disabled" });
    });
  }
}
