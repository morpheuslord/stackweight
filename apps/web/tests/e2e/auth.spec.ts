import { expect, test } from "@playwright/test";

const PASSWORD = "correct horse battery staple";

test("signs in and lands on projects", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill("cj@atlas.example");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/atlas-team\/projects$/);
  await expect(page.getByRole("heading", { name: "Projects" })).toBeVisible();
});

test('wrong password shows "Email or password is incorrect."', async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill("cj@atlas.example");
  await page.getByLabel("Password").fill("nope");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
});

test("TOTP step appears when enabled", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill("totp@atlas.example");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Enter your code" })).toBeVisible();
  await page.getByLabel("Six-digit code").fill("246810");
  await page.getByRole("button", { name: "Verify code" }).click();
  await expect(page).toHaveURL(/\/atlas-team\/projects$/);
});

test("SSO button only when OIDC configured", async ({ page }) => {
  await page.goto("/sign-in");
  await expect(page.getByRole("link", { name: "Sign in with Atlas SSO" })).toBeVisible();
});
