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
  await expect(page.getByRole("link", { name: "Continue with Atlas SSO" })).toBeVisible();
});

test("forgot password answers the same for any address", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByRole("link", { name: "Forgot it?" }).click();
  await expect(page).toHaveURL(/\/forgot-password$/);
  await page.getByLabel("Email").fill("someone@atlas.example");
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByText(/If an account exists for that address/)).toBeVisible();
});

test("a reset link sets a new password and leaves the address bar", async ({ page }) => {
  await page.goto("/reset-password?token=reset-mock-token");
  await expect(page).toHaveURL(/\/reset-password$/);
  await page.getByLabel("New password", { exact: true }).fill("a long new password");
  await page.getByLabel("Repeat the new password").fill("a long new password");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(page.getByText(/Every session of your account was signed out/)).toBeVisible();
});

test("an expired reset link says so before anyone types", async ({ page }) => {
  await page.goto("/reset-password?token=expired");
  await expect(page.getByRole("alert").filter({ hasText: "reset link" })).toContainText(
    "invalid, already used or expired",
  );
});
