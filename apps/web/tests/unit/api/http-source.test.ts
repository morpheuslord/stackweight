import { describe, expect, it } from "vitest";
import { createApiClient } from "@/lib/api/client";
import { createHttpSource, directoryId } from "@/lib/api/http-source";
import { needsSecondFactor } from "@/lib/api/types";
import { fakeServer, ME, ORG, SESSION } from "./fake-server";

type Routes = Parameters<typeof fakeServer>[0];

function source(routes: Routes) {
  const server = fakeServer(routes);
  const api = createHttpSource(
    createApiClient({
      baseUrl: "http://stackweight.test",
      fetch: server.fetch,
      cookies: () => "sw_csrf=tok",
    }),
  );
  return { api, requests: server.requests };
}

const PROJECT = {
  id: "prj-1",
  org_id: ORG.id,
  slug: "shop",
  name: "Shop",
  created_at: "2026-12-01T00:00:00Z",
  settings: {},
  my_permissions: ["project.read", "scan.create", "project.access.manage"],
  created_by: "usr-1",
  mine: true,
};

const MEMBER = {
  user_id: "usr-2",
  email: "asha@atlas.example",
  display_name: null,
  role: "member",
  joined_at: "2026-12-01T00:00:00Z",
};

describe("session and account", () => {
  it("login returns the TOTP challenge as the server sends it", async () => {
    const { api, requests } = source({
      "POST /api/v1/auth/login": { body: { mfa_required: true, mfa_token: "mfa-1" } },
    });
    const result = await api.login("cj@atlas.example", "pw");
    expect(needsSecondFactor(result)).toBe(true);
    expect(requests[0]?.body).toEqual({ email: "cj@atlas.example", password: "pw" });
  });

  it("login without a second factor returns the session", async () => {
    const { api } = source({ "POST /api/v1/auth/login": { body: SESSION } });
    const result = await api.login("cj@atlas.example", "pw");
    expect(needsSecondFactor(result)).toBe(false);
  });

  it("verifyTotp sends the challenge after a password, and none after single sign-on", async () => {
    const { api, requests } = source({ "POST /api/v1/auth/mfa/totp/verify": { body: SESSION } });
    await api.verifyTotp("mfa-1", "123456");
    await api.verifyTotp(null, "123456");
    expect(requests[0]?.body).toEqual({ mfa_token: "mfa-1", code: "123456" });
    expect(requests[1]?.body).toEqual({ code: "123456" });
  });

  it("me joins the user and their organisations", async () => {
    const { api } = source({
      "GET /api/v1/auth/me": { body: ME },
      "GET /api/v1/orgs": { body: [ORG] },
    });
    const me = await api.me();
    expect(me).toMatchObject({ name: "CJ", initials: "CJ", orgs: [ORG] });
    expect(me.mfa_enrolment_required).toBe(false);
  });

  it("me asks for a second factor once an organisation starts to require one", async () => {
    const { api } = source({
      "GET /api/v1/auth/me": { body: { ...ME, mfa_enrolment_required: true } },
      "GET /api/v1/orgs": { body: [ORG] },
    });
    expect(await api.me()).toMatchObject({ orgs: [ORG], mfa_enrolment_required: true });
  });

  it("me marks a session that may only enrol a second factor", async () => {
    const { api } = source({
      "GET /api/v1/auth/me": { body: { ...ME, display_name: null } },
      "GET /api/v1/orgs": {
        status: 403,
        body: { title: "Forbidden", status: 403, code: "mfa_enrolment_required" },
      },
    });
    const me = await api.me();
    expect(me).toMatchObject({ name: "cj", orgs: [], mfa_enrolment_required: true });
  });

  it("password, TOTP and logout calls use the server's paths and bodies", async () => {
    const { api, requests } = source({
      "POST /api/v1/auth/password": { body: SESSION },
      "POST /api/v1/auth/mfa/totp/setup": {
        body: { secret_uri: "otpauth://totp/x?secret=ABC", recovery_codes: ["a"] },
      },
      "POST /api/v1/auth/mfa/totp/confirm": { body: SESSION },
      "DELETE /api/v1/auth/mfa/totp": { status: 204 },
      "POST /api/v1/auth/logout": { status: 204 },
    });
    await api.changePassword("old-password", "new-password-long");
    await api.totpSetup();
    await api.totpConfirm("654321");
    await api.totpDisable("654321");
    await api.logout();
    expect(requests.map((r) => `${r.method} ${r.path}`)).toEqual([
      "POST /api/v1/auth/password",
      "POST /api/v1/auth/mfa/totp/setup",
      "POST /api/v1/auth/mfa/totp/confirm",
      "DELETE /api/v1/auth/mfa/totp",
      "POST /api/v1/auth/logout",
    ]);
    expect(requests[0]?.body).toEqual({
      current_password: "old-password",
      new_password: "new-password-long",
    });
    expect(requests[3]?.body).toEqual({ code: "654321" });
    expect(requests.every((r) => r.headers.get("X-CSRF-Token") === "tok")).toBe(true);
  });

  it("acceptInvite sends a body only when creating an account", async () => {
    const accepted = { org_id: ORG.id, role: "member", session: null };
    const { api, requests } = source({ "POST /api/v1/invites/inv-1/accept": { body: accepted } });
    await api.acceptInvite("inv-1");
    await api.acceptInvite("inv-1", { password: "a-long-password", display_name: "Asha" });
    expect(requests[0]?.body).toBeUndefined();
    expect(requests[1]?.body).toEqual({ password: "a-long-password", display_name: "Asha" });
  });
});

describe("organisations and projects", () => {
  it("resolves an organisation slug to its id", async () => {
    const { api, requests } = source({
      "GET /api/v1/orgs": { body: [ORG] },
      "GET /api/v1/orgs/org-1": { body: { ...ORG, my_permissions: ["org.read"] } },
    });
    await api.org("atlas");
    expect(requests.map((r) => r.path)).toEqual(["/api/v1/orgs", "/api/v1/orgs/org-1"]);
    await expect(api.org("nope")).rejects.toMatchObject({ status: 404 });
  });

  it("lists projects with the role and permissions the list carries, one request in all", async () => {
    const editor = {
      ...PROJECT,
      id: "prj-2",
      slug: "billing",
      name: "Billing",
      my_role: "editor",
      my_permissions: ["project.read", "scan.read", "scan.create"],
      created_by: null,
      mine: false,
    };
    const { api, requests } = source({
      "GET /api/v1/orgs": { body: [ORG] },
      "GET /api/v1/orgs/org-1/projects": { body: [{ ...PROJECT, my_role: "maintainer" }, editor] },
    });
    const list = await api.projects("atlas");
    expect(list.map((p) => [p.slug, p.my_role])).toEqual([
      ["shop", "maintainer"],
      ["billing", "editor"],
    ]);
    expect(list[1]?.my_permissions).toEqual(editor.my_permissions);
    expect(list[0]).toMatchObject({ settings: {}, latest_scan: null });
    expect(list.map((p) => p.mine)).toEqual([true, false]);
    expect(requests.map((r) => r.path)).toEqual(["/api/v1/orgs", "/api/v1/orgs/org-1/projects"]);
  });

  it("falls back to the role the permissions imply when the server sends none", async () => {
    const { api } = source({
      "GET /api/v1/orgs": { body: [ORG] },
      "GET /api/v1/orgs/org-1/projects": { body: [{ ...PROJECT, my_role: null }] },
    });
    const [project] = await api.projects("atlas");
    expect(project?.my_role).toBe("maintainer");
  });

  it("opens one project from the list and its scans, without fetching the project again", async () => {
    const { api, requests } = source({
      "GET /api/v1/orgs": { body: [ORG] },
      "GET /api/v1/orgs/org-1/projects": { body: [{ ...PROJECT, my_role: "maintainer" }] },
      "GET /api/v1/projects/prj-1/scans": { body: [] },
    });
    const project = await api.project("atlas", "shop");
    expect(project).toMatchObject({ id: "prj-1", my_role: "maintainer", summary: "No scans yet" });
    expect(requests.map((r) => r.path)).not.toContain("/api/v1/projects/prj-1");
    await expect(api.project("atlas", "nope")).rejects.toMatchObject({ status: 404 });
  });

  it("passes audit filters as query parameters", async () => {
    const { api, requests } = source({ "GET /api/v1/orgs/org-1/audit": { body: [] } });
    await api.orgAudit("org-1", { action: "team.created", limit: 50 });
    const query = new URLSearchParams(requests[0]?.search);
    expect(query.get("action")).toBe("team.created");
    expect(query.get("limit")).toBe("50");
  });
});

describe("access grants and agent keys", () => {
  const people: Routes = {
    "GET /api/v1/projects/prj-1": { body: PROJECT },
    "GET /api/v1/orgs/org-1/members": { body: [MEMBER] },
    "GET /api/v1/orgs/org-1/teams": { body: [] },
  };

  it("adds a grant by replacing the list with the new subject in it", async () => {
    const existing = {
      id: "g-1",
      subject_type: "team",
      subject_id: "team-1",
      role: "viewer",
    };
    const { api, requests } = source({
      ...people,
      "GET /api/v1/projects/prj-1/grants": { body: [existing] },
      "PUT /api/v1/projects/prj-1/grants": (req) => ({
        body: (req.body as object[]).map((g, i) => ({ ...g, id: `g-${String(i + 1)}` })),
      }),
    });
    const grant = await api.addGrant("prj-1", directoryId("user", "usr-2"), "editor");
    const put = requests.find((r) => r.method === "PUT");
    expect(put?.body).toEqual([
      { subject_type: "team", subject_id: "team-1", role: "viewer" },
      { subject_type: "user", subject_id: "usr-2", role: "editor" },
    ]);
    expect(grant).toMatchObject({ label: "asha", detail: MEMBER.email, role: "editor" });
  });

  it("lists implicit maintainers first, then grants", async () => {
    const { api } = source({
      ...people,
      "GET /api/v1/projects/prj-1/grants": {
        body: [{ id: "g-1", subject_type: "user", subject_id: "usr-2", role: "viewer" }],
      },
    });
    const rows = await api.grants("prj-1");
    expect(rows.map((r) => [r.subject_type, r.implicit])).toEqual([
      ["org_role", true],
      ["user", false],
    ]);
  });

  it("creating an agent key returns the token once as the key", async () => {
    const key = {
      id: "key-1",
      name: "ci",
      prefix: "swk_ab12",
      created_by: "usr-2",
      created_at: "2026-12-20T00:00:00Z",
      expires_at: "2027-03-20T00:00:00Z",
      revoked_at: null,
      last_used_at: null,
      last_used_ip: null,
      scopes: ["scan.submit"],
    };
    const { api, requests } = source({
      ...people,
      "POST /api/v1/projects/prj-1/agent-keys": {
        status: 201,
        body: { key, token: "swk_ab12_secret" }, // gitleaks:allow (made-up test token)
      },
    });
    const created = await api.createAgentKey("prj-1", "ci");
    expect(created).toMatchObject({ key: "swk_ab12_secret", created_by: "asha" }); // gitleaks:allow
    expect(created.scopes).toEqual(["scan.submit"]);
    expect(requests[0]?.body).toEqual({ name: "ci", expires_in_days: 90, scopes: ["scan.submit"] });
  });

  it("sends the chosen scopes when a key may also read results", async () => {
    const key = {
      id: "key-2",
      name: "gate",
      prefix: "swk_ab12_x",
      created_by: "usr-2",
      created_at: "2026-12-20T00:00:00Z",
      expires_at: "2027-01-20T00:00:00Z",
      revoked_at: null,
      last_used_at: null,
      last_used_ip: null,
      scopes: ["results.read", "scan.submit"],
    };
    const { api, requests } = source({
      ...people,
      "POST /api/v1/projects/prj-1/agent-keys": {
        status: 201,
        body: { key, token: "swk_ab12_secret2" }, // gitleaks:allow (made-up test token)
      },
    });
    const created = await api.createAgentKey("prj-1", "gate", 30, ["scan.submit", "results.read"]);
    expect(created.scopes).toEqual(["results.read", "scan.submit"]);
    expect(requests[0]?.body).toEqual({
      name: "gate",
      expires_in_days: 30,
      scopes: ["scan.submit", "results.read"],
    });
  });
});
