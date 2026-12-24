import { expect, test, type Page } from "@playwright/test";

/**
 * Refreshes docs/assets/screenshots (README and docs) at 1440 by 900, in light and dark.
 * Run with `pnpm screenshots` (mock mode).
 */
const OUT = "../../docs/assets/screenshots";
const WORKSPACE = "/atlas-team/p/dating-app/scans/scan_14";

const SHOP = "/atlas-team/p/storefront/scans/scan_s4";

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
      await expect(p.getByRole("heading", { name: "Scans" })).toBeVisible();
      await expect(p.getByRole("link", { name: "14", exact: true })).toBeVisible();
      await p.waitForLoadState("networkidle");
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
  { name: "workspace-requests", path: WORKSPACE, ready: view("Requests") },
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
      await p.getByRole("button", { name: /items to review/ }).click();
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
    path: "/atlas-team/p/dating-app/settings",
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
      await expect(page.locator(".animate-pulse")).toHaveCount(0);
      await page.screenshot({ path: `${OUT}/${s.name}-${theme}.png`, animations: "disabled" });
    });
  }
}
