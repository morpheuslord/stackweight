/**
 * Global setup for runs against a stack: builds what rbac.spec.ts and
 * history-live.spec.ts need through the API.
 *
 * As the second instance administrator it creates an organisation, a project and a scan of
 * the fixture stack, invites four people (three members and an admin), accepts each
 * invitation with a new password, and grants the members viewer, editor and maintainer on
 * the project. The result goes to the workers in STACKWEIGHT_E2E_WORLD. Names carry a run
 * id, so the setup can run again against the same database.
 */
import { randomUUID } from "node:crypto";
import { request } from "@playwright/test";
import {
  ADMIN_PASSWORD,
  Api,
  RBAC_ADMIN_EMAIL,
  type RoleName,
  STACK_URL,
  WORLD_VARIABLE,
  type World,
  fixtureArchive,
  waitForScan,
} from "./stack";

const INVITES: { name: RoleName; orgRole: "member" | "admin" }[] = [
  { name: "viewer", orgRole: "member" },
  { name: "editor", orgRole: "member" },
  { name: "maintainer", orgRole: "member" },
  { name: "orgAdmin", orgRole: "admin" },
];

const GRANTS: Partial<Record<RoleName, string>> = {
  viewer: "viewer",
  editor: "editor",
  maintainer: "maintainer",
};

export default async function stackSetup(): Promise<void> {
  if (!ADMIN_PASSWORD) throw new Error("Set STACKWEIGHT_E2E_PASSWORD for the stack run.");
  const run = randomUUID().slice(0, 8);
  const ctx = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
  try {
    const admin = await Api.signIn(ctx, RBAC_ADMIN_EMAIL, ADMIN_PASSWORD);
    const slug = `rbac-${run}`;
    const org = await admin.json<{ id: string; slug: string }>("POST", "/orgs", {
      data: { name: `RBAC ${run}`, slug },
    });
    const project = await admin.json<{ id: string; slug: string }>(
      "POST",
      `/orgs/${org.id}/projects`,
      { data: { name: "Dating app", slug: "dating-app" } },
    );
    const scan = await admin.json<{ id: string }>("POST", `/projects/${project.id}/scans/upload`, {
      body: fixtureArchive(),
      contentType: "application/zip",
    });
    await waitForScan(admin, scan.id);

    const password = `e2e-${randomUUID()}`;
    const emails = {} as Record<RoleName, string>;
    for (const invite of INVITES) {
      const email = `${invite.name.toLowerCase()}-${run}@example.com`;
      emails[invite.name] = email;
      const created = await admin.json<{ link: string | null }>("POST", `/orgs/${org.id}/invites`, {
        data: { email, role: invite.orgRole },
      });
      const token = created.link?.split("/").pop();
      if (!token) throw new Error("The invitation was emailed, so its link is unknown.");
      // A separate context: accepting without a session creates the account.
      const guest = await request.newContext({ baseURL: STACK_URL, ignoreHTTPSErrors: true });
      try {
        const res = await guest.post(`/api/v1/invites/${token}/accept`, {
          data: { password, display_name: invite.name },
        });
        if (!res.ok()) throw new Error(`accept ${email}: ${String(res.status())}`);
      } finally {
        await guest.dispose();
      }
    }

    const members = await admin.json<{ user_id: string; email: string }[]>(
      "GET",
      `/orgs/${org.id}/members`,
    );
    const users = {} as World["users"];
    for (const name of Object.keys(emails) as RoleName[]) {
      const member = members.find((m) => m.email === emails[name]);
      if (!member) throw new Error(`${emails[name]} did not join the organisation`);
      users[name] = { id: member.user_id, email: emails[name] };
    }
    const grants = Object.entries(GRANTS).map(([name, role]) => ({
      subject_type: "user",
      subject_id: users[name as RoleName].id,
      role,
    }));
    await admin.json("PUT", `/projects/${project.id}/grants`, { data: grants });

    const built: World = {
      org: { id: org.id, slug: org.slug },
      project: { id: project.id, slug: project.slug },
      scanId: scan.id,
      password,
      users,
    };
    process.env[WORLD_VARIABLE] = JSON.stringify(built);
  } finally {
    await ctx.dispose();
  }
}
