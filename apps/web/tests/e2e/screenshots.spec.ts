import { expect, test, type Page } from "@playwright/test";

/** Refreshes docs/screenshots for the README. Run with `pnpm screenshots`. */
const shots: {
  name: string;
  path: string;
  ready: (page: Page) => Promise<void>;
  theme?: "light" | "dark";
}[] = [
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
    },
  },
  { name: "scan-workspace", path: "/atlas-team/p/dating-app/scans/scan_14", ready: workspaceReady },
  {
    name: "scan-workspace-dark",
    path: "/atlas-team/p/dating-app/scans/scan_14",
    ready: workspaceReady,
    theme: "dark",
  },
  {
    name: "coverage-and-unknowns",
    path: "/atlas-team/p/dating-app/scans/scan_14",
    ready: async (p) => {
      await workspaceReady(p);
      await p.getByRole("button", { name: /items to review/ }).click();
      await expect(p.getByRole("heading", { name: "Coverage and unknowns" })).toBeVisible();
    },
  },
  {
    name: "definitions",
    path: "/atlas-team/p/dating-app/definitions",
    ready: async (p) => {
      await expect(p.getByRole("heading", { name: "Script" })).toBeVisible();
    },
  },
  {
    name: "access-and-agent-keys",
    path: "/atlas-team/p/dating-app/settings",
    ready: async (p) => {
      await expect(p.getByRole("heading", { name: "Agent keys" })).toBeVisible();
    },
  },
];

async function workspaceReady(page: Page) {
  await expect(page.getByTestId("monthly-total")).toHaveText("$897");
  await expect(page.locator(".react-flow__node-resource").first()).toBeVisible();
  await page.waitForTimeout(600);
}

for (const s of shots) {
  test(s.name, async ({ page }) => {
    await page.emulateMedia({ colorScheme: s.theme ?? "light", reducedMotion: "reduce" });
    await page.goto(s.path);
    await s.ready(page);
    await page.screenshot({ path: `docs/screenshots/${s.name}.png`, animations: "disabled" });
  });
}
