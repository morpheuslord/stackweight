// @vitest-environment node
/**
 * Runs the HTTP source against a real server: sign-in, CSRF, organisations, invitations,
 * teams, projects, grants, agent keys, TOTP and password change. Skipped unless
 * STACKWEIGHT_LIVE_API names a server with a superadmin; see docs/getting-started/web.md.
 * It creates a new organisation on every run, so point it at a throwaway database.
 */
import { createHmac } from "node:crypto";
import { describe, expect, it } from "vitest";
import { createApiClient } from "@/lib/api/client";
import { createHttpSource, directoryId } from "@/lib/api/http-source";
import { needsSecondFactor } from "@/lib/api/types";

const BASE = process.env.STACKWEIGHT_LIVE_API ?? "";
const ADMIN_EMAIL = process.env.STACKWEIGHT_LIVE_EMAIL ?? "admin@example.com";
const ADMIN_PASSWORD = process.env.STACKWEIGHT_LIVE_PASSWORD ?? "correct horse battery staple";

function jarFetch() {
  const jar = new Map<string, string>();
  const fetchFn = async (req: Request) => {
    const headers = new Headers(req.headers);
    if (jar.size) headers.set("cookie", [...jar].map(([k, v]) => `${k}=${v}`).join("; "));
    const res = await fetch(new Request(req, { headers }));
    for (const c of res.headers.getSetCookie()) {
      const [pair] = c.split(";");
      const [k, ...v] = (pair ?? "").split("=");
      const value = v.join("=").replace(/^"|"$/g, "");
      if (!k) continue;
      if (/max-age=0|expires=Thu, 01 Jan 1970/i.test(c) || value === "") jar.delete(k);
      else jar.set(k, value);
    }
    return res;
  };
  return { jar, fetchFn };
}

function session() {
  const { jar, fetchFn } = jarFetch();
  const client = createApiClient({
    baseUrl: BASE,
    fetch: fetchFn,
    cookies: () => [...jar].map(([k, v]) => `${k}=${v}`).join("; "),
  });
  return { jar, api: createHttpSource(client), fetchFn };
}

function totp(secretUri: string, offset = 0): string {
  const secret = new URL(secretUri).searchParams.get("secret") ?? "";
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, ""))
    bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g)?.map((b) => parseInt(b, 2)) ?? []);
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offset));
  const h = createHmac("sha1", key).update(counter).digest();
  const o = (h[h.length - 1] ?? 0) & 0xf;
  const n = (h.readUInt32BE(o) & 0x7fffffff) % 1_000_000;
  return String(n).padStart(6, "0");
}

describe.skipIf(!BASE)("live server", () => {
  it("runs the whole account and organisation flow", async () => {
    const admin = session();
    const login = await admin.api.login(ADMIN_EMAIL, ADMIN_PASSWORD);
    expect(needsSecondFactor(login)).toBe(false);
    expect([...admin.jar.keys()].sort()).toEqual(["sw_csrf", "sw_session"]);
    const me = await admin.api.me();
    expect(me.email).toBe(ADMIN_EMAIL);

    // CSRF: an unsafe request without the header is refused.
    const raw = await admin.fetchFn(
      new Request(`${BASE}/api/v1/orgs`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name: "X", slug: "x-csrf" }),
      }),
    );
    expect(raw.status).toBe(403);

    const slug = `atlas-${String(Date.now()).slice(-6)}`;
    const org = await admin.api.createOrg("Atlas", slug);
    const detail = await admin.api.org(slug);
    expect(detail.id).toBe(org.id);

    const invited = `asha-${slug}@example.com`;
    const inv = await admin.api.createInvite(org.id, invited, "member");
    expect(inv.link).toContain("/invite/");
    const token = inv.link?.split("/invite/")[1] ?? "";
    expect((await admin.api.invites(org.id)).length).toBe(1);

    const asha = session();
    await expect(asha.api.me()).rejects.toMatchObject({ status: 401 });
    const accepted = await asha.api.acceptInvite(token, {
      password: "a long enough password",
      display_name: "Asha",
    });
    expect(accepted.session).toBeTruthy();
    const ashaMe = await asha.api.me();
    expect(ashaMe.orgs.map((o) => o.slug)).toEqual([slug]);

    const members = await admin.api.members(org.id);
    expect(members.length).toBe(2);
    const ashaId = ashaMe.id;
    await admin.api.changeMemberRole(org.id, ashaId, "admin");
    await admin.api.changeMemberRole(org.id, ashaId, "member");

    const team = await admin.api.createTeam(org.id, "Backend");
    await admin.api.addTeamMember(team.id, ashaId);
    await admin.api.renameTeam(team.id, "Backend team");
    expect((await admin.api.teams(org.id))[0]?.member_ids).toEqual([ashaId]);

    await admin.api.updateOrg(org.id, { name: null, settings: { display_currency: "EUR" } });
    expect((await admin.api.org(slug)).settings.display_currency).toBe("EUR");

    const project = await admin.api.createProject(org.id, "Shop", "shop");
    expect((await admin.api.projects(slug)).map((p) => p.slug)).toEqual(["shop"]);
    expect((await admin.api.project(slug, "shop")).my_role).toBe("maintainer");
    const dir = await admin.api.directory(project.id);
    expect(dir.map((d) => d.id).sort()).toEqual(
      [directoryId("team", team.id), directoryId("user", ashaId)].sort(),
    );
    const grant = await admin.api.addGrant(project.id, directoryId("user", ashaId), "viewer");
    expect(grant.label).toBe("Asha");
    const g2 = await admin.api.addGrant(project.id, directoryId("team", team.id), "editor");
    await admin.api.updateGrant(project.id, grant.id, "editor");
    const rows = await admin.api.grants(project.id);
    expect(rows.map((r) => [r.subject_type, r.role])).toEqual([
      ["org_role", "maintainer"],
      ["user", "editor"],
      ["team", "editor"],
    ]);
    await admin.api.removeGrant(project.id, g2.id);
    const key = await admin.api.createAgentKey(project.id, "ci-runner");
    expect(key.key.length).toBeGreaterThan(20);
    expect((await admin.api.agentKeys(project.id)).length).toBe(1);
    await admin.api.revokeAgentKey(project.id, key.id);
    const recent = await admin.api.audit(project.id);
    expect(recent[0]?.action).toBe("agent_key.revoked");
    const audit = await admin.api.orgAudit(org.id, { action: "team.created", limit: 50 });
    expect(audit.map((a) => a.action)).toEqual(["team.created"]);
    expect(
      (await admin.api.orgAudit(org.id, { actor_id: ashaId, limit: 50 })).length,
    ).toBeGreaterThan(0);

    // Asha, a member, sees the org but cannot manage it.
    const ashaOrg = await asha.api.org(slug);
    expect(ashaOrg.my_permissions).toEqual(["org.read"]);
    await expect(asha.api.invites(org.id)).rejects.toMatchObject({ status: 403 });
    expect((await asha.api.projects(slug)).map((p) => [p.slug, p.my_role])).toEqual([
      ["shop", "editor"],
    ]);

    // TOTP for Asha: enrol, sign out, sign in with the code step, remove it. The server
    // refuses a code twice in the same 30-second step, so the sign-in uses the next one.
    const setup = await asha.api.totpSetup();
    await asha.api.totpConfirm(totp(setup.secret_uri));
    await asha.api.logout();
    await expect(asha.api.me()).rejects.toMatchObject({ status: 401 });
    const step = await asha.api.login(invited, "a long enough password");
    expect(needsSecondFactor(step)).toBe(true);
    if (!needsSecondFactor(step)) return;
    await expect(asha.api.verifyTotp(step.mfa_token, "000000")).rejects.toMatchObject({
      status: 401,
    });
    await asha.api.verifyTotp(step.mfa_token, totp(setup.secret_uri, 1));
    expect((await asha.api.me()).totp_enabled).toBe(true);
    await expect(asha.api.totpDisable("000000")).rejects.toMatchObject({ status: 400 });
    await asha.api.totpDisable(setup.recovery_codes[0] ?? "");
    expect((await asha.api.me()).totp_enabled).toBe(false);

    await expect(
      asha.api.changePassword("wrong password here", "another long password"),
    ).rejects.toMatchObject({ status: 401 });
    await asha.api.changePassword("a long enough password", "another long password");
    expect((await asha.api.me()).email).toBe(invited);

    await admin.api.withdrawInvite(
      org.id,
      (await admin.api.createInvite(org.id, `x-${slug}@example.com`, "member")).invite.id,
    );
    await admin.api.removeTeamMember(team.id, ashaId);
    await admin.api.deleteTeam(team.id);
    await admin.api.removeMember(org.id, ashaId);
    await expect(asha.api.org(slug)).rejects.toMatchObject({ status: 404 });
    await admin.api.logout();
    await expect(admin.api.me()).rejects.toMatchObject({ status: 401 });
  }, 60_000);
});
