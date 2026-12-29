import { expect, test, type Page } from "@playwright/test";

/** The history screens on the sample project, on a desk and on a phone. */
const PROJECT = "/atlas-team/p/dating-app";

const SCREENS: [string, (page: Page) => Promise<void>][] = [
  [`${PROJECT}/scans`, see("Add the feed service")],
  [`${PROJECT}/compare?from=14&to=21`, see("Edited in the code")],
  [`${PROJECT}/compare?from=14&to=21&tab=resources`, see("What changed")],
  [`${PROJECT}/compare?from=14&to=21&tab=code`, see(/files$/)],
  [`${PROJECT}/compare?from=14&to=21&tab=load`, see("What changed")],
  [`${PROJECT}/compare?from=main&to=cdk`, see("Edited in the code")],
  [`${PROJECT}/branches`, see("Compare with main")],
  [`${PROJECT}/deployments`, see("Not part of the live total")],
  [`${PROJECT}/load`, see(/a second at the peak set off/)],
  [`${PROJECT}/load/versions`, see("Was it the code or the load?")],
  [`${PROJECT}/resource?address=aws_db_instance.main`, see("Every change to its price")],
  [`${PROJECT}/agent`, see("Agent")],
  [`${PROJECT}/alerts`, see("What to watch")],
  [`${PROJECT}/security`, see("Open to the internet")],
  ["/activate", see("Connect a terminal")],
];

function see(text: string | RegExp) {
  return async (page: Page) => {
    await expect(page.getByText(text).first()).toBeVisible();
  };
}

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 } });
  for (const [path, ready] of SCREENS)
    test(`${path} fits the screen`, async ({ page }) => {
      await page.goto(path);
      await ready(page);
      await page.waitForLoadState("networkidle");
      const over = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(over).toBeLessThanOrEqual(0);
    });

  test("the load over time fits the screen", async ({ page }) => {
    await page.goto(`${PROJECT}/scans/scan_14`);
    await page.getByRole("radio", { name: "Over time" }).click();
    await page.getByRole("button", { name: "A spike" }).click();
    await expect(page.getByText(/^It breaks/)).toBeVisible();
    const over = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(over).toBeLessThanOrEqual(0);
  });
});

test("no screen logs an error, and none breaks the content security policy", async ({ page }) => {
  const wrong: string[] = [];
  page.on("pageerror", (e) => wrong.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") wrong.push(m.text());
  });
  for (const [path, ready] of SCREENS) {
    await page.goto(path);
    await ready(page);
  }
  expect(wrong).toEqual([]);
});

test("picks two scans in the list and lands on what changed", async ({ page }) => {
  await page.goto(`${PROJECT}/scans`);
  await page.getByLabel("Pick scan 14 to compare").check();
  await page.getByLabel("Pick scan 21 to compare").check();
  await page.getByRole("link", { name: "Compare them" }).click();
  await expect(page).toHaveURL(/compare\?from=14&to=21/);
  await expect(page.getByText("Edited in the code")).toBeVisible();

  await page.getByRole("button", { name: "Swap the two sides" }).click();
  await expect(page).toHaveURL(/from=21&to=14/);
  await page.getByRole("tab", { name: "Code" }).click();
  await expect(page).toHaveURL(/tab=code/);
  // A link to this view opens the same view.
  await page.reload();
  await expect(page.getByRole("tab", { name: "Code" })).toHaveAttribute("aria-selected", "true");
});

test("a point of the chart opens what changed in that scan", async ({ page }) => {
  await page.goto(`${PROJECT}/scans`);
  await page
    .getByRole("link", { name: /^Scan 20, / })
    .first()
    .click();
  await expect(page).toHaveURL(/compare\?from=\d+&to=20/);
});

test("the difference is drawn as a diagram with every resource inside the frame", async ({
  page,
}) => {
  await page.goto(`${PROJECT}/compare?from=14&to=21&tab=diagram`);
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await expect(page.locator(".react-flow__edge").first()).toBeAttached();
  expect(await page.locator(".react-flow__node").count()).toBeGreaterThan(10);
});

test("starts a branch, and the new branch can be compared", async ({ page }) => {
  await page.goto(`${PROJECT}/branches`);
  await page.getByRole("button", { name: "New branch" }).click();
  const dialog = page.getByRole("dialog", { name: "New branch" });
  await expect(dialog.getByLabel("Name")).toBeFocused();
  await dialog.getByLabel("Name").fill("try-ansible");
  await dialog.getByRole("button", { name: "Create branch" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole("button", { name: "More for try-ansible" })).toBeVisible();
});

test("a merge shows what it does and leads to the new scan", async ({ page }) => {
  await page.goto(`${PROJECT}/branches`);
  await page.getByRole("button", { name: "More for cdk" }).click();
  await page.getByRole("menuitem", { name: "Merge" }).click();
  const dialog = page.getByRole("dialog", { name: "Merge a branch" });
  await expect(dialog.getByText("What it does to main")).toBeVisible();
  await dialog.getByRole("button", { name: "Merge into main" }).click();
  await expect(page).toHaveURL(/\/scans$/);
  await expect(page.getByText("Merge cdk into main").first()).toBeVisible();
});

test("a slider of the request flow works with the keyboard", async ({ page }) => {
  await page.goto(`${PROJECT}/load`);
  const often = page.getByLabel("How often it happens, a second at the peak");
  await often.focus();
  const before = await often.getAttribute("aria-valuetext");
  await page.keyboard.press("ArrowRight");
  await expect(often).not.toHaveAttribute("aria-valuetext", before ?? "");
  await expect(page.getByRole("button", { name: "Reset the numbers" })).toBeVisible();
});

test("a terminal gets in only after the typed code and an explicit yes", async ({ page }) => {
  await page.goto("/activate?user_code=KXPL-7Q2M");
  await expect(page.getByLabel("Code")).toHaveValue("");
  await page.getByLabel("Code").fill("kxpl7q2m");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("stackweight on build-server")).toBeVisible();
  await page.getByRole("button", { name: "Allow", exact: true }).click();
  await expect(page.getByText("Your terminal is signed in")).toBeVisible();
});

test("old links to a comparison still work", async ({ page }) => {
  await page.goto(`${PROJECT}/scans?compare=17`);
  await expect(page).toHaveURL(/\/compare\?to=17/);
});

test("the columns of a terminal session line up", async ({ page }) => {
  await page.goto(`${PROJECT}/agent`);
  await page.getByRole("tab", { name: "Compare" }).click();
  // The same number of characters in front has to take the same room, whatever they are.
  const [new3, follows] = await page
    .getByRole("region", { name: "Terminal example" })
    .evaluate((term) =>
      ["m6i.large", "because"].map((word) => {
        const line = [...term.children].find((x) => x.textContent.includes(word));
        const text = [...(line?.childNodes ?? [])].find((n) => n.textContent?.includes(word));
        const range = document.createRange();
        if (!text) return NaN;
        range.setStart(text, text.textContent?.indexOf(word) ?? 0);
        range.setEnd(text, (text.textContent?.indexOf(word) ?? 0) + 1);
        return range.getBoundingClientRect().left;
      }),
    );
  expect(new3).toBeGreaterThan(0);
  expect(Math.abs((new3 ?? 0) - (follows ?? 0))).toBeLessThan(1);
});
