import { expect, test } from "@playwright/test";
import { zip } from "../zip";

/** Picking the environment a zip is read for, in both themes and from the keyboard. */
const PROJECT = "/atlas-team/p/dating-app";
const ARCHIVE = {
  name: "infra.zip",
  mimeType: "application/zip",
  buffer: zip(
    ["main.tf", "prod.tfvars", "staging.tfvars"].map((name) => ({ name, data: Buffer.from("") })),
  ),
};

for (const colorScheme of ["light", "dark"] as const)
  test.describe(colorScheme, () => {
    test.use({ colorScheme });

    test("the new scan form asks for the environment", async ({ page }) => {
      await page.goto(`${PROJECT}/scans`);
      await page.getByRole("button", { name: "New scan" }).click();
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Choose a .zip file to upload").setInputFiles(ARCHIVE);
      const select = dialog.getByLabel("Environment");
      await expect(select).toHaveValue("");
      await select.focus();
      await page.keyboard.press("p");
      await expect(select).toHaveValue("prod");
      await expect(dialog.getByText("Reads prod.tfvars too.")).toBeVisible();
      await dialog.getByRole("button", { name: "Scan and save" }).click();
      await expect(page.getByRole("dialog", { name: /^Scan #\d+ is in$/ })).toBeVisible();
    });

    test("a scan says what the values it left out would change", async ({ page }) => {
      await page.goto(`${PROJECT}/scans/scan_14`);
      const drivers = page.getByRole("complementary", { name: "Load drivers" });
      await expect(drivers.getByText("prod.tfvars makes 6 of aws_instance.api")).toBeVisible();
      // It came from a terminal, so that is where it can be read for another one.
      await expect(drivers.getByRole("combobox", { name: "Environment" })).toBeDisabled();
      await expect(drivers.getByText("stackweight push --env prod")).toBeVisible();
    });
  });
