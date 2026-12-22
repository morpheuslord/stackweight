/**
 * Role-based access in the web app, and on the server behind it.
 *
 * In mock mode one fixture user holds a different role on each project and organisation:
 * viewer on analytics-gcp, editor on payments-edge, maintainer on dating-app, admin of
 * homelab and instance administrator. Against a stack (STACKWEIGHT_E2E_BASE_URL) the global
 * setup in support/stack-setup.ts creates one account per role on a fresh organisation and
 * project, and the tests tagged @api also call the server directly with each role to confirm
 * that it refuses what the screens hide. Those need no browser, so `--grep @api` runs them
 * on machines without Chromium.
 */
import { type Page, expect, request, test } from "@playwright/test";
import {
  ADMIN_PASSWORD,
  Api,
  LIVE,
  RBAC_ADMIN_EMAIL,
  type RoleName,
  STACK_URL,
  fixtureArchive,
  world,
} from "./support/stack";

const MOCK_PASSWORD = "correct horse battery staple";

/** Who signs in, and where that role applies. */
interface Seat {
  email: string;
  password: string;
  org: string;
  project: string;
  /** A finished scan of `project`, when there is one to open. */
  scan: string | null;
}

const MOCK_SEATS: Record<RoleName | "superadmin", Seat> = {
  viewer: mockSeat("atlas-team", "analytics-gcp"),
  editor: mockSeat("atlas-team", "payments-edge"),
  maintainer: mockSeat("atlas-team", "dating-app", "scan_14"),
  orgAdmin: mockSeat("homelab", ""),
  superadmin: mockSeat("atlas-team", ""),
};

function mockSeat(org: string, project: string, scan: string | null = null): Seat {
  return { email: "cj@atlas.example", password: MOCK_PASSWORD, org, project, scan };
}

function seat(role: RoleName | "superadmin"): Seat {
  if (!LIVE) return MOCK_SEATS[role];
  const w = world();
  const where = { org: w.org.slug, project: w.project.slug, scan: w.scanId };
  if (role === "superadmin") return { email: RBAC_ADMIN_EMAIL, password: ADMIN_PASSWORD, ...where };
  return { email: w.users[role].email, password: w.password, ...where };
}

async function signIn(page: Page, s: Seat): Promise<void> {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(s.email);
  await page.getByLabel("Password").fill(s.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/projects$/);
}

const projectPath = (s: Seat, rest = "") => `/${s.org}/p/${s.project}${rest}`;

test.describe("controls follow the role", () => {
  test("viewer sees no edit, upload or settings controls", async ({ page }) => {
    const s = seat("viewer");
    await signIn(page, s);

    await page.goto(projectPath(s));
    await expect(page.getByText("You have view access, so you cannot start scans.")).toBeVisible();
    await expect(page.getByLabel("Choose a .zip file to upload")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Create agent key" })).toHaveCount(0);

    await page.goto(projectPath(s, "/access"));
    await expect(page.getByText(/You need maintainer access/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Who can use this project" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Create key" })).toHaveCount(0);

    await page.goto(projectPath(s, "/benchmarks"));
    await expect(page.getByText(/Importing results needs editor access/)).toBeVisible();

    if (LIVE) {
      // The fixture data has no scan on the mock viewer's project, and the mock user owns
      // its organisation and administers the instance, so these run against a stack only.
      await page.goto(projectPath(s, `/scans/${s.scan ?? ""}`));
      await expect(page.getByText("Changes are not saved. You have view access.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Save as scenario" })).toHaveCount(0);

      await page.goto(`/${s.org}/members`);
      await expect(page.getByRole("heading", { name: "Members", level: 1 })).toBeVisible();
      await expect(page.getByRole("button", { name: "Add member" })).toHaveCount(0);
      await page.goto(`/${s.org}/invitations`);
      await expect(page.getByText(/cannot open invitations/)).toBeVisible();

      await page.getByRole("button", { name: /^Account menu for / }).click();
      await expect(page.getByRole("menuitem", { name: "Organisation settings" })).toBeVisible();
      await expect(page.getByRole("menuitem", { name: "Instance administration" })).toHaveCount(0);
    }
  });

  test("editor cannot open project access settings", async ({ page }) => {
    const s = seat("editor");
    await signIn(page, s);

    await page.goto(projectPath(s));
    await expect(page.getByLabel("Choose a .zip file to upload")).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Create agent key" })).toHaveCount(0);

    await page.goto(projectPath(s, "/access"));
    await expect(page.getByText(/You need maintainer access/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Who can use this project" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add access" })).toHaveCount(0);

    if (s.scan) {
      await page.goto(projectPath(s, `/scans/${s.scan}`));
      await expect(page.getByRole("button", { name: "Save as scenario" })).toBeVisible();
      await expect(page.getByText("Changes are not saved. You have view access.")).toHaveCount(0);
    }
  });

  test("maintainer manages grants and keys", async ({ page }) => {
    const s = seat("maintainer");
    await signIn(page, s);

    await page.goto(projectPath(s, "/access"));
    await expect(page.getByRole("heading", { name: "Who can use this project" })).toBeVisible();
    await expect(page.getByLabel("Person or team")).toBeVisible();
    await expect(page.getByRole("button", { name: "Add access" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Agent keys", exact: true })).toBeVisible();

    await page.getByRole("button", { name: "New key" }).click();
    await page.getByLabel("New key name").fill(`e2e-${String(Date.now()).slice(-6)}`);
    await page.getByRole("button", { name: "Create key" }).click();
    await expect(page.getByTestId("new-agent-key")).toHaveText(/\S{16,}/);

    if (s.scan) {
      await page.goto(projectPath(s, `/scans/${s.scan}`));
      await expect(page.getByRole("button", { name: "Save as scenario" })).toBeVisible();
    }
  });

  test("org admin manages members but cannot make an owner", async ({ page }) => {
    const s = seat("orgAdmin");
    await signIn(page, s);

    await page.goto(`/${s.org}/members`);
    await expect(page.getByRole("button", { name: "Add member" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Invitations" })).toBeVisible();
    const roles = page.getByLabel("Role", { exact: true }).locator("option");
    await expect(roles).toHaveText(["Admin", "Member"]);

    await page.getByRole("link", { name: "Invitations" }).click();
    const inviteRoles = page.getByLabel("Role", { exact: true }).locator("option");
    await expect(inviteRoles).not.toContainText(["Owner"]);
  });

  test("superadmin sees instance admin", async ({ page }) => {
    const s = seat("superadmin");
    await signIn(page, s);

    // The menu's name gains the person's name once the app has loaded them.
    await page.getByRole("button", { name: /^Account menu for / }).click();
    await page.getByRole("menuitem", { name: "Instance administration" }).click();
    await expect(page).toHaveURL(/\/admin$/);
    await expect(
      page.getByRole("heading", { name: "Instance administration", level: 1 }),
    ).toBeVisible();
    await expect(page.getByText(/Only a superadmin can manage prices/)).toHaveCount(0);
  });
});

test.describe("the server enforces each role @api", () => {
  test.skip(!LIVE, "calls the server; runs only against a stack");

  /** Signs in as one role in a context of its own, runs `body` and closes the context. */
  async function as(role: RoleName, body: (api: Api) => Promise<void>): Promise<void> {
    const s = seat(role);
    const ctx = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
    try {
      await body(await Api.signIn(ctx, s.email, s.password));
    } finally {
      await ctx.dispose();
    }
  }

  /**
   * Sends the project's grants back unchanged with PUT, which only a maintainer may do, and
   * returns the status. Every member may read the grants.
   */
  async function replaceGrantsUnchanged(api: Api, projectId: string): Promise<number> {
    const grants = await api.json<{ subject_type: string; subject_id: string; role: string }[]>(
      "GET",
      `/projects/${projectId}/grants`,
    );
    const same = grants.map(({ subject_type, subject_id, role }) => ({
      subject_type,
      subject_id,
      role,
    }));
    return (await api.raw("PUT", `/projects/${projectId}/grants`, { data: same })).status();
  }

  test("viewer reads but cannot upload, save or change grants", async () => {
    const w = world();
    await as("viewer", async (api) => {
      expect((await api.raw("GET", `/projects/${w.project.id}`)).status()).toBe(200);
      expect((await api.raw("GET", `/scans/${w.scanId}/graph`)).status()).toBe(200);
      const upload = await api.raw("POST", `/projects/${w.project.id}/scans/upload`, {
        body: fixtureArchive(),
        contentType: "application/zip",
      });
      expect(upload.status()).toBe(403);
      expect((await api.raw("GET", `/scans/${w.scanId}/scenarios`)).status()).toBe(200);
      const save = await api.raw("POST", `/scans/${w.scanId}/scenarios`, {
        data: { name: "Not allowed" },
      });
      expect(save.status()).toBe(403);
      expect(await replaceGrantsUnchanged(api, w.project.id)).toBe(403);
    });
  });

  test("editor cannot change grants or create agent keys", async () => {
    const w = world();
    await as("editor", async (api) => {
      expect(await replaceGrantsUnchanged(api, w.project.id)).toBe(403);
      const key = await api.raw("POST", `/projects/${w.project.id}/agent-keys`, {
        data: { name: "editor-key" },
      });
      expect(key.status()).toBe(403);
    });
  });

  test("maintainer changes grants and creates agent keys", async () => {
    const w = world();
    await as("maintainer", async (api) => {
      const grants = await api.json<{ role: string }[]>("GET", `/projects/${w.project.id}/grants`);
      expect(grants.map((g) => g.role).sort()).toEqual(["editor", "maintainer", "viewer"]);
      expect(await replaceGrantsUnchanged(api, w.project.id)).toBe(200);
      const key = await api.raw("POST", `/projects/${w.project.id}/agent-keys`, {
        data: { name: "maintainer-key", expires_in_days: 1 },
      });
      expect(key.status()).toBe(201);
    });
  });

  test("org admin cannot make an owner or administer the instance", async () => {
    const w = world();
    await as("orgAdmin", async (api) => {
      const members = `/orgs/${w.org.id}/members/${w.users.viewer.id}`;
      expect((await api.raw("PATCH", members, { data: { role: "member" } })).status()).toBe(200);
      expect((await api.raw("PATCH", members, { data: { role: "owner" } })).status()).toBe(403);
      const refresh = await api.raw("POST", "/pricing/refresh", { data: { providers: ["aws"] } });
      expect(refresh.status()).toBe(403);
    });
  });
});
