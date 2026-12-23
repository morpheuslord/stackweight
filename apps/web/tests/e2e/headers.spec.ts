import { expect, test } from "@playwright/test";

const PAGES = [
  "/sign-in",
  "/atlas-team/projects",
  "/atlas-team/p/dating-app/scans/scan_14",
  "/atlas-team/p/dating-app/definitions",
  "/atlas-team/p/dating-app/scans/scan_12/files",
  "/atlas-team/p/dating-app/benchmarks",
  "/admin",
];

test("response has CSP with nonce, HSTS, nosniff, Referrer-Policy, Permissions-Policy, frame-ancestors none", async ({
  request,
  page,
}) => {
  // next start serves plain HTTP; Caddy in front of it sets X-Forwarded-Proto.
  const res = await request.get("/sign-in", { headers: { "x-forwarded-proto": "https" } });
  const h = res.headers();
  const csp = h["content-security-policy"] ?? "";
  const nonce = /script-src 'self' 'nonce-([A-Za-z0-9+/=]+)' 'strict-dynamic'/.exec(csp)?.[1];
  expect(nonce).toBeTruthy();
  expect(csp).toContain("frame-ancestors 'none'");
  expect(csp).toContain("object-src 'none'");
  expect(csp).toContain("base-uri 'none'");
  expect(h["strict-transport-security"]).toMatch(/max-age=\d+/);
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["referrer-policy"]).toBe("strict-origin-when-cross-origin");
  expect(h["permissions-policy"]).toContain("camera=()");

  // Every script the page runs carries the nonce of the response that served it. Read them
  // from the parsed document rather than matching the HTML text.
  const served = await page.goto("/sign-in");
  const pageCsp = served?.headers()["content-security-policy"] ?? "";
  const pageNonce = /'nonce-([A-Za-z0-9+/=]+)'/.exec(pageCsp)?.[1];
  expect(pageNonce).toBeTruthy();
  const nonces = await page.$$eval("script", (els) => els.map((el) => el.nonce));
  expect(nonces.length).toBeGreaterThan(0);
  for (const value of nonces) expect(value).toBe(pageNonce);
});

test("plain HTTP gets no HSTS and a new nonce per response", async ({ request }) => {
  const a = await request.get("/sign-in");
  const b = await request.get("/sign-in");
  expect(a.headers()["strict-transport-security"]).toBeUndefined();
  expect(a.headers()["content-security-policy"]).not.toBe(b.headers()["content-security-policy"]);
});

for (const path of PAGES) {
  test(`no Content-Security-Policy violations on ${path}`, async ({ page }) => {
    const violations: string[] = [];
    page.on("console", (m) => {
      if (m.type() === "error" && /Content Security Policy|Content-Security-Policy/i.test(m.text()))
        violations.push(m.text());
    });
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    expect(violations).toEqual([]);
  });
}

test("the skip link is the first stop and moves focus to the main content", async ({ page }) => {
  await page.goto("/atlas-team/p/dating-app/benchmarks");
  await page.waitForLoadState("networkidle");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/#main$/);
});

test("only the code editor pages let scripts add <style> elements", async ({ request }) => {
  const styleElem = async (path: string) => {
    const csp = (await request.get(path)).headers()["content-security-policy"] ?? "";
    return /style-src-elem ([^;]+)/.exec(csp)?.[1] ?? "";
  };
  expect(await styleElem("/atlas-team/p/dating-app/definitions")).toContain("'unsafe-inline'");
  expect(await styleElem("/atlas-team/p/dating-app/scans/scan_12/files")).toContain(
    "'unsafe-inline'",
  );
  for (const path of [
    "/sign-in",
    "/atlas-team/projects",
    "/atlas-team/p/dating-app/benchmarks",
    "/atlas-team/p/dating-app/scans/scan_14",
  ]) {
    const value = await styleElem(path);
    expect(value, path).toMatch(/'nonce-[A-Za-z0-9+/=]+'/);
    expect(value, path).not.toContain("'unsafe-inline'");
  }
});
