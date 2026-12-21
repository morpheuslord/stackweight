/**
 * Smoke test against a running stack (STACKWEIGHT_E2E_BASE_URL), never in mock mode: the
 * first administrator signs in, creates an organisation and a project, uploads the
 * dating-app fixture stack, waits for the scan and works in the workspace. The administrator
 * must have no organisation yet; tools/ci/compose-e2e.sh starts from an empty database.
 */
import { expect, test } from "@playwright/test";
import { ADMIN_EMAIL, ADMIN_PASSWORD, LIVE, fixtureArchive } from "./support/stack";

test.skip(!LIVE, "runs only against a stack; set STACKWEIGHT_E2E_BASE_URL");

test("sign in, upload a stack and work with its scan", async ({ page }) => {
  const slug = `e2e-${String(Date.now()).slice(-6)}`;

  await test.step("sign in", async () => {
    await page.goto("/sign-in");
    await page.getByLabel("Email").fill(ADMIN_EMAIL);
    await page.getByLabel("Password").fill(ADMIN_PASSWORD);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByLabel("Organisation name")).toBeVisible();
  });

  await test.step("create an organisation", async () => {
    await page.getByLabel("Organisation name").fill("End to end");
    await page.getByLabel("Slug").fill(slug);
    await page.getByRole("button", { name: "Create organisation" }).click();
    await expect(page).toHaveURL(new RegExp(`/${slug}/projects$`));
    await expect(page.getByRole("heading", { name: "Projects" })).toBeVisible();
  });

  await test.step("create a project", async () => {
    await page.getByRole("button", { name: "New project" }).click();
    const form = page.getByRole("form", { name: "New project" });
    await form.getByLabel("Project name").fill("Dating app");
    await form.getByLabel("Slug").fill("dating-app");
    await form.getByRole("button", { name: "Create project" }).click();
    await expect(page).toHaveURL(new RegExp(`/${slug}/p/dating-app$`));
    await expect(page.getByRole("heading", { name: "Dating app", level: 1 })).toBeVisible();
  });

  await test.step("upload the fixture stack and wait for the scan", async () => {
    await page.getByLabel("Choose a .zip file to upload").setInputFiles({
      name: "aws_dating_app.zip",
      mimeType: "application/zip",
      buffer: fixtureArchive(),
    });
    await expect(page.getByRole("progressbar", { name: "Scan 1 progress" })).toHaveAttribute(
      "aria-valuenow",
      "100",
      { timeout: 120_000 },
    );
    const open = page.getByRole("link", { name: "Open scan 1" });
    await expect(open).toBeVisible({ timeout: 30_000 });
    await open.click();
  });

  await test.step("open the workspace", async () => {
    await expect(page).toHaveURL(new RegExp(`/${slug}/p/dating-app/scans/[^/]+$`));
    await expect(page.getByTestId("monthly-total")).toHaveText(/\S/, { timeout: 60_000 });
    await expect(page.locator(".react-flow__node-resource").first()).toBeVisible();
  });

  await test.step("switch lenses", async () => {
    const lenses = page.getByRole("group", { name: "Lenses" });
    for (const name of ["Cost", "Bottlenecks", "Load"]) {
      await lenses.getByRole("button", { name, exact: true }).click();
      await expect(lenses.getByRole("button", { name, exact: true })).toHaveAttribute(
        "aria-pressed",
        "true",
      );
    }
    await expect(lenses.getByRole("button", { name: "Cost", exact: true })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  await test.step("open the inspector", async () => {
    const inspector = page.getByRole("complementary", { name: "Inspector" });
    await page.locator('.react-flow__node[data-id="aws_db_instance.main"]').click();
    const heading = inspector.getByRole("heading", { level: 2 }).first();
    await expect(heading).toBeVisible();
    await expect(heading).not.toHaveText("Inspector");
  });
});
