import { expect, test, type Page } from "@playwright/test";

const DEFINITIONS = "/atlas-team/p/dating-app/definitions";

/** Collects CSP violation reports from the console, as headers.spec.ts does. */
function watchCsp(page: Page): string[] {
  const violations: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error" && /Content Security Policy|Content-Security-Policy/i.test(m.text()))
      violations.push(m.text());
  });
  return violations;
}

const editor = (page: Page) => page.locator(".monaco-editor").first();

test("Monaco loads from the app bundle under the page's CSP", async ({ page }) => {
  const violations = watchCsp(page);
  const foreign: string[] = [];
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (/^https?:$/.test(url.protocol) && url.hostname !== "localhost") foreign.push(r.url());
  });
  await page.goto(DEFINITIONS);
  await expect(editor(page)).toBeVisible();
  // Highlighting comes from the theme rules Monaco writes into <style> elements.
  await expect(page.locator(".monaco-editor .view-line").first()).toContainText("# dating app");
  await expect(
    page.getByText("Press Escape, then Tab, to move focus out of the editor."),
  ).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(violations).toEqual([]);
  expect(foreign).toEqual([]);
});

test("the schema check marks an unknown key", async ({ page }) => {
  await page.goto(DEFINITIONS);
  await expect(editor(page)).toBeVisible();
  await page.locator(".monaco-editor .view-lines").click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type("\nnot_a_section: 1");
  await expect(page.locator(".monaco-editor .squiggly-error").first()).toBeVisible({
    timeout: 15_000,
  });
});

test("the server's diagnostic is a marker on its line", async ({ page }) => {
  await page.goto(DEFINITIONS);
  await expect(editor(page)).toBeVisible();
  await expect(page.getByRole("list", { name: "Problems" })).toContainText("Warning on line 27");
  await expect(page.locator(".monaco-editor .squiggly-warning").first()).toBeVisible();
});

test("Escape then Tab moves focus out of the editor", async ({ page }) => {
  await page.goto(DEFINITIONS);
  await expect(editor(page)).toBeVisible();
  await page.locator(".monaco-editor .view-lines").click();
  const input = page.getByRole("textbox", { name: /Definition script, YAML/ });
  await expect(input).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(input).toBeFocused();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Tab");
  await expect(input).not.toBeFocused();
});

test("arriving by client-side navigation still ends in the code editor", async ({ page }) => {
  await page.goto("/atlas-team/p/dating-app/benchmarks");
  await page.waitForLoadState("networkidle");
  await page.getByRole("link", { name: "Definitions" }).click();
  await expect(page).toHaveURL(new RegExp(`${DEFINITIONS}$`));
  await expect(editor(page)).toBeVisible({ timeout: 15_000 });
});
