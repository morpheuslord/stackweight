/**
 * The history, compare, branches, deployments, load and terminal sign-in screens against a
 * running server, worker and database. One project goes from empty to a system of four
 * deployments on two clouds, the way a person would take it there; each test needs those before
 * it. tools/ci/compose-e2e.sh loads made-up prices for the photo shop first, so everything here
 * has a price, but no test expects a certain amount.
 */
import AxeBuilder from "@axe-core/playwright";
import {
  type APIRequestContext,
  type Cookie,
  type Page,
  expect,
  request,
  test,
} from "@playwright/test";
import {
  ADMIN_PASSWORD,
  Api,
  RBAC_ADMIN_EMAIL,
  type RoleName,
  STACK_URL,
  waitForScan,
  world,
} from "./support/stack";
import { type Part, type ShopEdits, WHOLE, shopArchive, shopLoad } from "./support/shop";

test.describe.configure({ mode: "serial" });

const SLUG = `shop-${String(Date.now()).slice(-7)}`;
let projectId = "";
let base = "";
let apis: Record<RoleName | "admin", Api>;
let contexts: APIRequestContext[] = [];

interface Row {
  kind: string;
  delta_usd: string | null;
  headline?: string;
  comparison?: string;
  scan?: { id: string; number: number; total_usd: string | null; branch: string };
}

async function apiFor(email: string, password: string): Promise<Api> {
  const ctx = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
  contexts.push(ctx);
  return Api.signIn(ctx, email, password);
}

test.beforeAll(async () => {
  const w = world();
  const admin = await apiFor(RBAC_ADMIN_EMAIL, ADMIN_PASSWORD);
  apis = {
    admin,
    viewer: await apiFor(w.users.viewer.email, w.password),
    editor: await apiFor(w.users.editor.email, w.password),
    maintainer: await apiFor(w.users.maintainer.email, w.password),
    orgAdmin: await apiFor(w.users.orgAdmin.email, w.password),
  };
  const project = await admin.json<{ id: string }>("POST", `/orgs/${w.org.id}/projects`, {
    data: { name: "Photo shop", slug: SLUG },
  });
  projectId = project.id;
  base = `/${w.org.slug}/p/${SLUG}`;
  const grants = (["viewer", "editor", "maintainer"] as const).map((role) => ({
    subject_type: "user",
    subject_id: w.users[role].id,
    role,
  }));
  await admin.json("PUT", `/projects/${projectId}/grants`, { data: grants });
});

test.afterAll(async () => {
  await Promise.all(contexts.map((c) => c.dispose()));
  contexts = [];
});

/** One session for each role: the server lets nobody sign in over and over again. */
const sessions = new Map<RoleName, Cookie[]>();

async function signIn(page: Page, role: RoleName): Promise<void> {
  const known = sessions.get(role);
  if (known) {
    await page.context().addCookies(known);
    return;
  }
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(world().users[role].email);
  await page.getByLabel("Password").fill(world().password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/projects$/);
  sessions.set(role, await page.context().cookies());
}

/** Uploads through the API and waits until the scan is read and priced. */
async function send(
  parts: Part[],
  edits: ShopEdits,
  message: string,
  branch = "main",
): Promise<number> {
  const where = new URLSearchParams({ message, branch }).toString();
  const scan = await apis.editor.json<{ id: string; number: number }>(
    "POST",
    `/projects/${projectId}/scans/upload?${where}`,
    { body: shopArchive(parts, edits), contentType: "application/zip" },
  );
  await waitForScan(apis.editor, scan.id);
  return scan.number;
}

/** The rows of the history once every comparison in it is worked out. */
async function history(query = ""): Promise<Row[]> {
  let rows: Row[] = [];
  await expect
    .poll(
      async () => {
        ({ rows } = await apis.viewer.json<{ rows: Row[] }>(
          "GET",
          `/projects/${projectId}/history?limit=200${query}`,
        ));
        return rows.filter((r) => r.comparison === "working").length;
      },
      { timeout: 90_000 },
    )
    .toBe(0);
  return rows;
}

async function noAxeProblem(page: Page, where: string): Promise<void> {
  const found = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect
    .soft(
      found.violations.map((v) => `${v.id}: ${v.nodes[0]?.html.slice(0, 200) ?? ""}`),
      where,
    )
    .toEqual([]);
}

const row = (page: Page, message: string) =>
  page
    .getByRole("list", { name: "Scans, newest first" })
    .getByRole("listitem")
    .filter({ hasText: message });

test("an empty project leads to the first scan", async ({ page }) => {
  await signIn(page, "editor");
  for (const path of ["/scans", "/deployments", "/load", "/load/versions", "/branches"]) {
    await page.goto(`${base}${path}`);
    await expect(page.getByRole("main").getByRole("heading").first()).toBeVisible();
    await expect(page.getByText("could not be loaded")).toHaveCount(0);
  }
  await page.goto(`${base}/scans`);
  await page.getByRole("button", { name: "Send the first scan" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator('input[type="file"]').setInputFiles({
    name: "shop.zip",
    mimeType: "application/zip",
    buffer: shopArchive(["infra"]),
  });
  await dialog.getByLabel("What did you change?").fill("The shop on two servers");
  await dialog.getByRole("button", { name: "Scan and save" }).click();
  await expect(page.getByRole("dialog", { name: "Scan #1 is in" })).toBeVisible({
    timeout: 60_000,
  });
  await page.getByRole("button", { name: "Done" }).click();
  await expect(row(page, "The shop on two servers")).toContainText("$");
});

test("a second scan says what it changed, right in the dialog", async ({ page }) => {
  await apis.editor.json("POST", `/projects/${projectId}/definition-sets`, {
    data: { name: "Shop load", source_yaml: shopLoad(), message: "What the users do" },
  });
  await expect
    .poll(async () => (await history()).some((r) => r.kind === "load"), { timeout: 60_000 })
    .toBe(true);
  await signIn(page, "editor");
  await page.goto(`${base}/scans?new=1`);
  const dialog = page.getByRole("dialog");
  await dialog.locator('input[type="file"]').setInputFiles({
    name: "shop.zip",
    mimeType: "application/zip",
    buffer: shopArchive(["infra"], { servers: 3 }),
  });
  await dialog.getByLabel("What did you change?").fill("A third API server");
  await dialog.getByRole("button", { name: "Scan and save" }).click();
  await expect(page.getByRole("dialog", { name: "Scan #2 is in" })).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByText("Against scan #1")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "See what changed" }).click();
  await expect(page).toHaveURL(/compare\?from=1&to=2/);
  await expect(page.getByText("api-3 added").first()).toBeVisible();
});

test("the rows of the history add up to the newest total", async () => {
  await send(["infra", "photos", "archive"], { servers: 3 }, "Resize and archive the photos");
  await send(WHOLE, { servers: 3 }, "A staging copy");
  const rows = await history();
  const scans = rows.filter((r) => r.kind === "scan");
  const first = Number(scans.at(-1)?.scan?.total_usd);
  const last = Number(scans[0]?.scan?.total_usd);
  const moved = rows.reduce((a, r) => a + Number(r.delta_usd ?? 0), 0);
  expect(first).toBeGreaterThan(0);
  expect(first + moved).toBeCloseTo(last, 6);
  expect(scans[0]?.headline).toContain("staging");
});

test("the history shows its chart, its rows and the way to a comparison", async ({ page }) => {
  await signIn(page, "editor");
  await page.goto(`${base}/scans`);
  await expect(row(page, "A staging copy")).toContainText("Terraform on AWS");
  await expect(row(page, "Load definition v1")).toContainText("no code changed");
  await page.getByRole("switch", { name: "Price and load changes" }).click();
  await expect(row(page, "Load definition v1")).toHaveCount(0);
  await page
    .getByRole("tab", { name: "Load" })
    .or(page.getByRole("radio", { name: "Load" }))
    .click();
  await expect(page.getByRole("heading", { name: "Users each scan can hold" })).toBeVisible();
  await page.getByLabel("Pick scan 2 to compare").check();
  await page.getByLabel("Pick scan 4 to compare").check();
  await page.getByRole("link", { name: "Compare them" }).click();
  await expect(page).toHaveURL(/from=2&to=4/);
});

test("a comparison opens in every tab and both ways round", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto(`${base}/compare?from=1&to=4`);
  await expect(page.getByText("Edited in the code")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Load definition", { exact: true })).toBeVisible();

  await page.getByRole("tab", { name: "Resources" }).click();
  await expect(page.getByRole("link", { name: "api-3" })).toBeVisible();
  await page.getByRole("tab", { name: "Diagram" }).click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  // The folder's name in front of an address is no new resource.
  const gone = page.locator(".react-flow__node", { hasText: "standby" });
  await expect(gone).toHaveCount(2);
  await page.getByRole("tab", { name: "Code" }).click();
  await expect(page.getByRole("heading", { name: /infra\/main\.tf/ })).toBeVisible();
  await page.getByRole("tab", { name: "Load" }).click();
  await expect(page.getByRole("heading", { name: "Corrections, in order" })).toBeVisible();
  // The map marks the servers, which the limit names as one group.
  await expect(page.locator(".react-flow__node", { hasText: "34%" }).first()).toBeVisible();

  await page.getByRole("button", { name: "Swap the two sides" }).click();
  await expect(page).toHaveURL(/from=4&to=1/);
  await page.getByRole("tab", { name: "Price" }).click();
  await expect(page.getByText("api-3 removed").first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("switch", { name: "Same prices and load" }).click();
  await expect(page.getByText("Edited in the code")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Load definition", { exact: true })).toHaveCount(0);
});

test("a deployment becomes a copy, and an overlap gets an owner", async ({ page }) => {
  await send(WHOLE, { servers: 3, overlap: true }, "The function declares the bucket too");
  await signIn(page, "maintainer");
  await page.goto(`${base}/deployments`);
  await expect(page.getByText("Between clouds")).toBeVisible();
  await expect(page.getByText("Not part of the live total")).toHaveCount(0);

  await page.getByRole("button", { name: "More for staging" }).click();
  await page.getByRole("menuitem", { name: "It's a test or staging copy" }).click();
  await expect(page.getByText("Not part of the live total")).toBeVisible();
  await page.getByRole("button", { name: "photos owns it" }).click();
  await expect(page.getByRole("button", { name: "photos owns it" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  interface Deployments {
    total_usd: string;
    shared_usd: string;
    crossings: { usd: string }[];
    deployments: { name: string; role: string; total_usd: string }[];
  }
  let seen: Deployments | undefined;
  // The total follows once the worker has priced the system without its copy.
  await expect
    .poll(
      async () => {
        seen = await apis.viewer.json<Deployments>("GET", `/projects/${projectId}/deployments`);
        const live = seen.deployments.filter((d) => d.role === "live");
        const parts = [
          ...live.map((d) => d.total_usd),
          ...seen.crossings.map((c) => c.usd),
          seen.shared_usd,
        ];
        return Math.abs(parts.reduce((a, x) => a + Number(x), 0) - Number(seen.total_usd)) < 1e-6
          ? live.length
          : -1;
      },
      { timeout: 60_000 },
    )
    .toBe(3);
  expect(Number(seen?.deployments.find((d) => d.name === "staging")?.total_usd)).toBeGreaterThan(0);
  await expect
    .poll(async () => (await history()).filter((r) => r.kind === "settings").length, {
      timeout: 60_000,
    })
    .toBeGreaterThan(0);
});

test("two branches change the same thing, and the merge asks which one stays", async ({ page }) => {
  await signIn(page, "editor");
  await page.goto(`${base}/branches`);
  await page.getByRole("button", { name: "New branch" }).click();
  const dialog = page.getByRole("dialog", { name: "New branch" });
  await dialog.getByLabel("Name").fill("bigger-disk");
  await dialog.getByRole("button", { name: "Create branch" }).click();
  await expect(dialog).toBeHidden();
  await send(WHOLE, { servers: 3, disk: 200 }, "Double the disk", "bigger-disk");
  await send(WHOLE, { servers: 3, disk: 150 }, "Half more disk");

  await page.reload();
  await expect(page.getByText("against main")).toContainText("$");
  // Each branch has a total; one that leaves items out says so beside it.
  await expect(page.getByText("not priced", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "More for bigger-disk" }).click();
  await page.getByRole("menuitem", { name: "Merge" }).click();
  const merge = page.getByRole("dialog", { name: "Merge a branch" });
  await expect(merge.getByText("Choose which one stays.")).toBeVisible({ timeout: 60_000 });
  await expect(merge.getByRole("button", { name: "Merge into main" })).toBeDisabled();
  for (const choice of await merge.getByRole("radio", { name: /^From bigger-disk/ }).all())
    await choice.check();
  await expect(merge.getByText("What it does to main")).toBeVisible({ timeout: 60_000 });
  await merge.getByRole("button", { name: "Merge into main" }).click();
  await expect(page).toHaveURL(/\/scans$/);
  await expect(row(page, "Merge bigger-disk into main")).toBeVisible();
  await history();
  await page.goto(`${base}/compare?from=bigger-disk&to=main`);
  await expect(page.getByText("$0").first()).toBeVisible({ timeout: 60_000 });
});

test("a branch only one scan is on can still be deleted, after a warning", async ({ page }) => {
  await apis.editor.json("POST", `/projects/${projectId}/branches`, {
    data: { name: "dead-end", from: "main" },
  });
  await send(WHOLE, { servers: 4 }, "Four servers", "dead-end");
  await signIn(page, "editor");
  await page.goto(`${base}/branches`);
  await page.getByRole("button", { name: "More for dead-end" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete dead-end?" });
  await expect(dialog.getByText("1 scan is on no other branch.")).toBeVisible();
  await dialog.getByRole("button", { name: "Delete branch" }).click();
  await expect(page.getByRole("button", { name: "More for dead-end" })).toHaveCount(0);
  await page.goto(`${base}/scans`);
  await expect(row(page, "Four servers")).toBeVisible();
});

test("tags, the live mark and an earlier version brought back", async ({ page }) => {
  await signIn(page, "maintainer");
  await page.goto(`${base}/scans`);
  await row(page, "A third API server")
    .getByRole("button", { name: /More|Menu|Actions/ })
    .click();
  await page.getByRole("menuitem", { name: "Tags" }).click();
  const tags = page.getByRole("dialog", { name: "Tags of scan #2" });
  await tags.getByLabel("New tag").fill("v1.0");
  await tags.getByRole("button", { name: "Add tag" }).click();
  await expect(tags.getByRole("button", { name: "Remove tag v1.0" })).toBeVisible();
  await tags.getByRole("button", { name: "Done" }).click();
  await expect(row(page, "A third API server")).toContainText("v1.0");

  await row(page, "A third API server")
    .getByRole("button", { name: /More|Menu|Actions/ })
    .click();
  await page.getByRole("menuitem", { name: "Mark as live" }).click();
  await expect(row(page, "A third API server")).toContainText("live");
  await page.goto(`${base}/compare?from=v1.0&to=main`);
  await expect(page.getByText("Edited in the code")).toBeVisible({ timeout: 60_000 });

  await page.goto(`${base}/scans`);
  await row(page, "A third API server")
    .getByRole("button", { name: /More|Menu|Actions/ })
    .click();
  await page.getByRole("menuitem", { name: "Bring this version back" }).click();
  const back = page.getByRole("dialog", { name: "Bring a version back" });
  await expect(back.getByText(/^Against scan #/)).toBeVisible({ timeout: 60_000 });
  await back.getByRole("button", { name: "Bring scan #2 back" }).click();
  await expect(row(page, "Bring back scan #2")).toBeVisible({ timeout: 60_000 });
  await history();
  await send(WHOLE, { servers: 3, disk: 200 }, "All four again");
});

test("the request flow follows its sliders", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto(`${base}/load?action=share_photo`);
  await expect(page.getByRole("heading", { name: "Share photo", level: 1 })).toBeVisible();
  await expect(page.getByText(/crosses clouds/)).toBeVisible();
  await expect(page.getByText(/^Everything holds/)).toBeVisible();
  const users = page.getByLabel("Users");
  await users.focus();
  await page.keyboard.press("End");
  await expect(page.getByText(/goes over its limit/)).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Reset the numbers" }).click();
  await expect(page.getByText(/^Everything holds/)).toBeVisible({ timeout: 30_000 });
});

test("the load gets a new version, and the first one is used again", async ({ page }) => {
  await signIn(page, "editor");
  await page.goto(`${base}/load/versions`);
  await page.getByRole("button", { name: "Change the load" }).click();
  const dialog = page.getByRole("dialog", { name: "Change the load" });
  await dialog.getByLabel("Users").fill("300000");
  await dialog.getByLabel("What did you change?").fill("Half more users");
  await dialog.getByRole("button", { name: "Save as load v2" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Half more users").first()).toBeVisible();
  await history();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Compare two versions" })).toBeVisible();
  await expect(page.getByText(/On scan #\d+ this is/)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Was it the code or the load?")).toBeVisible();
  await page.getByRole("button", { name: "Use again: version 1" }).click();
  await expect(page.getByText("Bring back v1").first()).toBeVisible();

  // The price of now is that of the first version again, though it was worked out before v2's.
  const newest = (await history()).find((r) => r.kind === "scan")?.scan?.total_usd;
  await expect
    .poll(
      async () =>
        (await apis.viewer.json<{ total_usd: string }>("GET", `/projects/${projectId}/deployments`))
          .total_usd,
      { timeout: 60_000 },
    )
    .toBe(newest);
});

test("the load through the day is drawn when the definition says how it goes", async ({ page }) => {
  const sets = await apis.editor.json<{ id: string }[]>(
    "GET",
    `/projects/${projectId}/definition-sets`,
  );
  const hours = Array.from({ length: 24 }, (_, h) => (h < 8 ? 0.25 : h < 16 ? 1 : 1.75));
  await apis.editor.json("PUT", `/definition-sets/${sets[0]?.id ?? ""}`, {
    data: {
      source_yaml: `${shopLoad(1_800_000)}\ntime_profile: [${hours.join(", ")}]\n`,
      message: "A big day",
    },
  });
  await send(WHOLE, { servers: 4, disk: 200 }, "Four servers for the big day");
  await signIn(page, "viewer");
  await page.goto(`${base}/compare?from=main&to=2&tab=load`);
  await page.getByRole("button", { name: "Swap the two sides" }).click();
  await expect(page.getByRole("heading", { name: "Through the day" })).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByText(/over its limit from \d\d:00 to \d\d:00/)).toBeVisible();
  await expect(page.getByText(/(requests|reads|writes)\/s/).first()).toBeVisible();
});

test("a resource has one past, whatever its address was", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto(
    `${base}/resource?address=${encodeURIComponent("infra:aws_db_instance.primary")}`,
  );
  await expect(page.getByRole("heading", { name: "shop-primary", level: 1 })).toBeVisible();
  const changes = page.getByRole("region", { name: "Every change to its price" });
  await expect(changes.getByText("shop-primary added")).toBeVisible();
  await expect(changes.getByRole("link", { name: "scan #1", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "allocated_storage" })).toBeVisible();
});

test("a terminal signs in with the code somebody types here", async ({ page }) => {
  const terminal = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
  contexts.push(terminal);
  const started = await terminal.post("/api/v1/auth/device", {
    data: { client_name: "stackweight on build-server" },
  });
  const { device_code, user_code } = (await started.json()) as Record<string, string>;
  const ask = () => terminal.post("/api/v1/auth/device/token", { data: { device_code } });
  expect((await ask()).status()).toBe(202);

  await signIn(page, "editor");
  await page.goto(`/activate?user_code=${user_code ?? ""}`);
  await expect(page.getByLabel("Code")).toHaveValue("");
  await page.getByLabel("Code").fill(user_code ?? "");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("stackweight on build-server")).toBeVisible();
  await page.getByRole("button", { name: "Allow", exact: true }).click();
  await expect(page.getByText("Your terminal is signed in")).toBeVisible();

  let key = "";
  await expect
    .poll(
      async () => {
        const res = await ask();
        if (res.status() === 200) ({ key = "" } = (await res.json()) as { key?: string });
        return res.status();
      },
      { timeout: 30_000, intervals: [5_000] },
    )
    .toBe(200);
  const headers = { Authorization: `Bearer ${key}` };
  const mine = await terminal.get("/api/v1/agent/projects", { headers });
  expect(mine.status()).toBe(200);
  expect(await mine.text()).toContain(SLUG);

  await page.goto("/account");
  await expect(page.getByText("stackweight on build-server").first()).toBeVisible();
  await page
    .getByRole("button", { name: /^Disconnect/ })
    .first()
    .click();
  const sure = page.getByRole("dialog").getByRole("button", { name: /Disconnect/ });
  if (await sure.isVisible()) await sure.click();
  await expect
    .poll(async () => (await terminal.get("/api/v1/agent/projects", { headers })).status())
    .toBe(401);
});

test("a maintainer lets a terminal change the project, and takes that back", async ({ page }) => {
  const terminal = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
  contexts.push(terminal);
  const started = await terminal.post("/api/v1/auth/device", {
    data: { client_name: "stackweight on ops-laptop", allow_changes: true },
  });
  const { device_code, user_code } = (await started.json()) as Record<string, string>;

  await signIn(page, "maintainer");
  await page.goto("/activate");
  await page.getByLabel("Code").fill(user_code ?? "");
  await page.getByRole("button", { name: "Continue" }).click();
  const box = page.getByRole("checkbox", { name: /Also let it change projects/ });
  await expect(box).not.toBeChecked();
  await box.press("Space");
  await expect(box).toBeChecked();
  await page.getByRole("button", { name: "Allow", exact: true }).click();
  await expect(page.getByText("Your terminal is signed in")).toBeVisible();

  const got = await terminal.post("/api/v1/auth/device/token", { data: { device_code } });
  const { key } = (await got.json()) as { key: string };
  const change = async () =>
    (
      await terminal.patch(`/api/v1/projects/${projectId}`, {
        headers: { Authorization: `Bearer ${key}` },
        data: { settings: { accept_agent_code: false } },
      })
    ).status();
  expect(await change()).toBe(200);

  await page.goto(`${base}/access`);
  await page
    .getByRole("button", { name: "Stop stackweight on ops-laptop from changing projects" })
    .click();
  await expect.poll(change).toBe(403);
});

test("a viewer sees no control that changes something, and the server refuses it", async ({
  page,
}) => {
  await signIn(page, "viewer");
  await page.goto(`${base}/scans`);
  await expect(row(page, "Four servers for the big day")).toBeVisible();
  await expect(page.getByRole("button", { name: "New scan" })).toHaveCount(0);
  await page.goto(`${base}/branches`);
  await expect(page.getByText("bigger-disk").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "New branch" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^More for/ })).toHaveCount(0);
  await page.goto(`${base}/deployments`);
  await expect(page.getByText("Between clouds")).toBeVisible();
  await expect(page.getByRole("button", { name: /^More for/ })).toHaveCount(0);
  await page.goto(`${base}/load/versions`);
  await expect(page.getByText("What the users do").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Change the load" })).toHaveCount(0);

  const p = `/projects/${projectId}`;
  const refused: ["POST" | "PUT", string, unknown][] = [
    ["POST", `${p}/branches`, { name: "mine", from: "main" }],
    ["POST", `${p}/merges`, { from: "bigger-disk", into: "main" }],
    ["POST", `${p}/restores`, { scan: "1" }],
    ["PUT", `${p}/tags/v9`, { scan: "1" }],
  ];
  for (const [method, path, data] of refused)
    expect((await apis.viewer.raw(method, path, { data })).status(), path).toBe(403);
  expect((await apis.editor.raw("PUT", `${p}/tags/live`, { data: { scan: "1" } })).status()).toBe(
    403,
  );
});

const SCREENS = [
  "/scans",
  "/compare?from=2&to=main",
  "/compare?from=2&to=main&tab=resources",
  "/compare?from=2&to=main&tab=diagram",
  "/compare?from=2&to=main&tab=code",
  "/compare?from=2&to=main&tab=load",
  "/branches",
  "/deployments",
  "/load?action=share_photo",
  "/load/versions",
  "/resource?address=infra:aws_instance.api[0]",
  "/agent",
];

for (const theme of ["light", "dark"] as const)
  test(`every screen is accessible, quiet and fits, in the ${theme} theme`, async ({ page }) => {
    test.setTimeout(240_000);
    const wrong: string[] = [];
    page.on("pageerror", (e) => wrong.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") wrong.push(m.text());
    });
    await page.addInitScript((t) => {
      localStorage.setItem("stackweight-theme", t);
    }, theme);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await signIn(page, "maintainer");
    for (const width of [1440, 820, 390]) {
      await page.setViewportSize({ width, height: 900 });
      for (const path of SCREENS) {
        await page.goto(`${base}${path}`);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect(page.getByRole("status", { name: /^Loading/ })).toHaveCount(0);
        await page.waitForLoadState("networkidle");
        const over = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        );
        expect.soft(over, `${path} at ${String(width)}`).toBeLessThanOrEqual(0);
        if (width !== 820) await noAxeProblem(page, `${path} at ${String(width)}`);
      }
    }
    expect.soft(wrong).toEqual([]);
  });
