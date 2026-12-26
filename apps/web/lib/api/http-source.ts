/**
 * ApiSource over HTTP. Each method calls the server through the typed openapi-fetch client
 * and, where a screen needs more than one endpoint, joins the answers into the view shape
 * the screen already uses (for example a grant's label comes from the members and teams
 * lists). Scans and the workspace come from http-workspace.ts, definition sets and catalog
 * options from http-definitions.ts.
 */
import { dimensionName } from "../dimensions";
import { SSO_LABEL } from "../env";
import { unwrap, type ApiClient } from "./client";
import { ApiError } from "./errors";
import { createDefinitionsSource } from "./http-definitions";
import { createWorkspaceSource, type WorkspaceOptions } from "./http-workspace";
import { displayName, initialsOf } from "./people";
import type { ApiSource } from "./source";
import type {
  AgentKey,
  AuditEvent,
  Grant,
  Me,
  Member,
  Org,
  Permission,
  Project,
  ProjectRole,
  Schema,
  ServerAuditEvent,
  Team,
} from "./types";

type ProjectOut = Schema<"ProjectOut">;
type BaselineSummaryOut = Schema<"BaselineSummaryOut">;
type GrantOut = Schema<"GrantOut">;
type AgentKeyOut = Schema<"AgentKeyOut">;

/** The project role implied by a permission set, for labels when the server sends none. */
export function roleFromPermissions(perms: readonly Permission[]): ProjectRole {
  if (perms.includes("project.access.manage")) return "maintainer";
  if (perms.includes("scan.create")) return "editor";
  return "viewer";
}

const num = (v: string | number | null | undefined): number | null =>
  v === null || v === undefined || v === "" || !Number.isFinite(Number(v)) ? null : Number(v);

/** The project list's baseline figures, in the shape the project screens draw. */
export function toBaseline(b: BaselineSummaryOut | null | undefined): Project["baseline"] {
  if (!b) return null;
  const monthly = num(b.monthly_usd) ?? 0;
  const top = b.top_bottleneck;
  const util = top?.util_peak ?? null;
  return {
    monthly,
    range: { low: num(b.range_low_usd) ?? monthly, high: num(b.range_high_usd) ?? monthly },
    coverage: b.coverage_score ?? 0,
    unpriced: b.unpriced,
    assumed: b.assumed,
    first_bottleneck: top
      ? {
          label: top.address,
          detail: `${top.dimension ? dimensionName(top.dimension) : "load"} ${util === null ? "over its limit" : `at ${String(Math.round(util * 100))}% at peak`}`,
          util,
        }
      : null,
    hidden_monthly: num(b.hidden_usd) ?? 0,
    hidden_items: b.hidden_items.map((h) => ({
      rule_id: h.rule_id,
      title: h.title,
      monthly: num(h.monthly_usd),
      partial: h.partial,
      resources: h.resources,
    })),
    hidden_count: b.hidden_count,
    evaluated_at: b.evaluated_at,
  };
}

export function toProject(p: ProjectOut): Project {
  return {
    id: p.id,
    org_id: p.org_id,
    slug: p.slug,
    name: p.name,
    summary: "",
    my_role: p.my_role ?? roleFromPermissions(p.my_permissions),
    my_permissions: p.my_permissions,
    latest_scan: null,
    baseline: toBaseline(p.baseline),
    last_agent_contact: null,
    settings: p.settings,
    mine: p.mine,
  };
}

/** The server's default agent key lifetime; it accepts 1 to 365. */
export const DEFAULT_KEY_DAYS = 90;

const notFound = (detail: string): ApiError =>
  new ApiError({ type: "about:blank", title: "Not Found", status: 404, detail });

/** Directory ids carry the subject type so a grant can be built from the id alone. */
export function directoryId(type: "user" | "team", id: string): string {
  return `${type}:${id}`;
}

function parseDirectoryId(value: string): { subject_type: "user" | "team"; subject_id: string } {
  const [type, id] = value.split(":");
  if ((type !== "user" && type !== "team") || !id) throw notFound("That person or team");
  return { subject_type: type, subject_id: id };
}

async function optional<T>(call: Promise<T>, fallback: T): Promise<T> {
  try {
    return await call;
  } catch (error) {
    if (error instanceof ApiError && (error.status === 403 || error.status === 404))
      return fallback;
    throw error;
  }
}

function describeAudit(event: ServerAuditEvent): string {
  const data = event.data as Record<string, unknown>;
  const pick = (key: string) => (typeof data[key] === "string" ? data[key] : null);
  return pick("name") ?? pick("email") ?? pick("prefix") ?? pick("slug") ?? event.target_type;
}

export function createHttpSource(client: ApiClient, options: WorkspaceOptions = {}): ApiSource {
  const workspace = createWorkspaceSource(client, options);
  const orgs = () => unwrap(client.GET("/api/v1/orgs"));

  const orgId = async (slug: string): Promise<string> => {
    const org = (await orgs()).find((o) => o.slug === slug);
    if (!org) throw notFound("The organisation was not found, or you are not a member.");
    return org.id;
  };

  const getProject = (projectId: string) =>
    unwrap(
      client.GET("/api/v1/projects/{project_id}", { params: { path: { project_id: projectId } } }),
    );

  const members = (org: string) =>
    unwrap(client.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: org } } }));

  const teams = (org: string) =>
    unwrap(client.GET("/api/v1/orgs/{org_id}/teams", { params: { path: { org_id: org } } }));

  const serverGrants = (projectId: string) =>
    unwrap(
      client.GET("/api/v1/projects/{project_id}/grants", {
        params: { path: { project_id: projectId } },
      }),
    );

  const putGrants = (
    projectId: string,
    list: Pick<GrantOut, "subject_type" | "subject_id" | "role">[],
  ) =>
    unwrap(
      client.PUT("/api/v1/projects/{project_id}/grants", {
        params: { path: { project_id: projectId } },
        body: list.map(({ subject_type, subject_id, role }) => ({
          subject_type,
          subject_id,
          role,
        })),
      }),
    );

  /** Members and teams of the project's organisation, empty when the caller cannot list them. */
  const people = async (projectId: string) => {
    const project = await getProject(projectId);
    const [m, t] = await Promise.all([
      optional(members(project.org_id), [] as Member[]),
      optional(teams(project.org_id), [] as Team[]),
    ]);
    return { project, members: m, teams: t };
  };

  const toGrant = (g: GrantOut, m: Member[], t: Team[]): Grant => {
    if (g.subject_type === "user") {
      const member = m.find((x) => x.user_id === g.subject_id);
      return {
        id: g.id,
        subject_type: "user",
        label: member ? displayName(member) : "Former member",
        detail: member?.email ?? g.subject_id,
        role: g.role,
        implicit: false,
        granted_at: null,
        granted_by: null,
      };
    }
    const team = t.find((x) => x.id === g.subject_id);
    const count = team?.member_ids.length ?? 0;
    return {
      id: g.id,
      subject_type: "team",
      label: team?.name ?? "Deleted team",
      detail: `${String(count)} member${count === 1 ? "" : "s"}`,
      role: g.role,
      implicit: false,
      granted_at: null,
      granted_by: null,
    };
  };

  const grantRows = async (projectId: string): Promise<Grant[]> => {
    const [{ members: m, teams: t }, list] = await Promise.all([
      people(projectId),
      serverGrants(projectId),
    ]);
    const admins = m.filter((x) => x.role === "owner" || x.role === "admin");
    const implicit: Grant = {
      id: "org-admins",
      subject_type: "org_role",
      label: "Organisation owners and admins",
      detail: admins.map(displayName).join(", ") || "None listed",
      role: "maintainer",
      implicit: true,
      granted_at: null,
      granted_by: null,
    };
    return [implicit, ...list.map((g) => toGrant(g, m, t))];
  };

  const toKey = (k: AgentKeyOut, m: Member[]): AgentKey => {
    const creator = m.find((x) => x.user_id === k.created_by);
    return {
      id: k.id,
      name: k.name,
      prefix: k.prefix,
      expires_at: k.expires_at,
      revoked_at: k.revoked_at ?? null,
      last_used_at: k.last_used_at ?? null,
      last_used_ip: k.last_used_ip ?? null,
      created_by: creator ? displayName(creator) : "A former member",
      scopes: k.scopes,
      personal: k.personal,
    };
  };

  return {
    /* ---- Session and account ---- */
    authConfig: async () => {
      const label = SSO_LABEL ?? "single sign-on";
      try {
        const c = await unwrap(client.GET("/api/v1/auth/config"));
        return {
          oidc: { enabled: c.oidc.enabled, label },
          password_reset: c.password_reset,
          remember_days: c.remember_days,
        };
      } catch {
        // An older server without /auth/config: the build-time label decides.
        return {
          oidc: { enabled: Boolean(SSO_LABEL), label },
          password_reset: false,
          remember_days: 30,
        };
      }
    },
    login: (email, password, remember) =>
      unwrap(
        client.POST("/api/v1/auth/login", {
          body: remember ? { email, password, remember: true } : { email, password },
        }),
      ),
    verifyTotp: (mfaToken, code, remember) =>
      unwrap(
        client.POST("/api/v1/auth/mfa/totp/verify", {
          body: {
            ...(mfaToken ? { mfa_token: mfaToken } : {}),
            code,
            ...(remember ? { remember: true } : {}),
          },
        }),
      ),
    requestPasswordReset: async (email) => {
      await unwrap(client.POST("/api/v1/auth/password-reset/request", { body: { email } }));
    },
    checkPasswordReset: async (token) => {
      await unwrap(client.POST("/api/v1/auth/password-reset/check", { body: { token } }));
    },
    confirmPasswordReset: async (token, newPassword) => {
      await unwrap(
        client.POST("/api/v1/auth/password-reset/confirm", {
          body: { token, new_password: newPassword },
        }),
      );
    },
    logout: async () => {
      await unwrap(client.POST("/api/v1/auth/logout"));
    },
    me: async (): Promise<Me> => {
      const user = await unwrap(client.GET("/api/v1/auth/me"));
      let list: Org[] = [];
      // A session that began while a second factor was missing may only set one up.
      let enrolmentRequired = false;
      try {
        list = await orgs();
      } catch (error) {
        if (error instanceof ApiError && error.problem.code === "mfa_enrolment_required") {
          enrolmentRequired = true;
        } else {
          throw error;
        }
      }
      const name = displayName(user);
      return {
        ...user,
        name,
        initials: initialsOf(name),
        orgs: list,
        mfa_enrolment_required: enrolmentRequired || user.mfa_enrolment_required,
      };
    },
    changePassword: (currentPassword, newPassword) =>
      unwrap(
        client.POST("/api/v1/auth/password", {
          body: { current_password: currentPassword, new_password: newPassword },
        }),
      ),
    totpSetup: () => unwrap(client.POST("/api/v1/auth/mfa/totp/setup")),
    totpConfirm: (code) => unwrap(client.POST("/api/v1/auth/mfa/totp/confirm", { body: { code } })),
    totpDisable: async (code) => {
      await unwrap(client.DELETE("/api/v1/auth/mfa/totp", { body: { code } }));
    },
    acceptInvite: (token, account) =>
      unwrap(
        client.POST("/api/v1/invites/{token}/accept", {
          params: { path: { token } },
          ...(account ? { body: account } : {}),
        }),
      ),

    /* ---- Organisations ---- */
    orgs,
    createOrg: (name, slug) => unwrap(client.POST("/api/v1/orgs", { body: { name, slug } })),
    org: async (slug) =>
      unwrap(
        client.GET("/api/v1/orgs/{org_id}", { params: { path: { org_id: await orgId(slug) } } }),
      ),
    updateOrg: (id, patch) =>
      unwrap(
        client.PATCH("/api/v1/orgs/{org_id}", { params: { path: { org_id: id } }, body: patch }),
      ),
    members,
    addMember: (id, email, role) =>
      unwrap(
        client.POST("/api/v1/orgs/{org_id}/members", {
          params: { path: { org_id: id } },
          body: { email, role },
        }),
      ),
    changeMemberRole: (id, userId, role) =>
      unwrap(
        client.PATCH("/api/v1/orgs/{org_id}/members/{user_id}", {
          params: { path: { org_id: id, user_id: userId } },
          body: { role },
        }),
      ),
    removeMember: async (id, userId) => {
      await unwrap(
        client.DELETE("/api/v1/orgs/{org_id}/members/{user_id}", {
          params: { path: { org_id: id, user_id: userId } },
        }),
      );
    },
    invites: (id) =>
      unwrap(client.GET("/api/v1/orgs/{org_id}/invites", { params: { path: { org_id: id } } })),
    createInvite: (id, email, role) =>
      unwrap(
        client.POST("/api/v1/orgs/{org_id}/invites", {
          params: { path: { org_id: id } },
          body: { email, role },
        }),
      ),
    withdrawInvite: async (id, inviteId) => {
      await unwrap(
        client.DELETE("/api/v1/orgs/{org_id}/invites/{invite_id}", {
          params: { path: { org_id: id, invite_id: inviteId } },
        }),
      );
    },
    resendInvite: (id, inviteId) =>
      unwrap(
        client.POST("/api/v1/orgs/{org_id}/invites/{invite_id}/resend", {
          params: { path: { org_id: id, invite_id: inviteId } },
        }),
      ),
    teams,
    createTeam: (id, name) =>
      unwrap(
        client.POST("/api/v1/orgs/{org_id}/teams", {
          params: { path: { org_id: id } },
          body: { name },
        }),
      ),
    renameTeam: (teamId, name) =>
      unwrap(
        client.PATCH("/api/v1/teams/{team_id}", {
          params: { path: { team_id: teamId } },
          body: { name },
        }),
      ),
    deleteTeam: async (teamId) => {
      await unwrap(
        client.DELETE("/api/v1/teams/{team_id}", { params: { path: { team_id: teamId } } }),
      );
    },
    addTeamMember: (teamId, userId) =>
      unwrap(
        client.PUT("/api/v1/teams/{team_id}/members/{user_id}", {
          params: { path: { team_id: teamId, user_id: userId } },
        }),
      ),
    removeTeamMember: async (teamId, userId) => {
      await unwrap(
        client.DELETE("/api/v1/teams/{team_id}/members/{user_id}", {
          params: { path: { team_id: teamId, user_id: userId } },
        }),
      );
    },
    orgAudit: (id, filter) =>
      unwrap(
        client.GET("/api/v1/orgs/{org_id}/audit", {
          params: { path: { org_id: id }, query: filter },
        }),
      ),
    orgAuditActions: (id) =>
      unwrap(
        client.GET("/api/v1/orgs/{org_id}/audit/actions", {
          params: { path: { org_id: id } },
        }),
      ),

    /* ---- Projects ---- */
    /* The list carries each project's role and permissions; no request per project. */
    projects: async (slug) => {
      const id = await orgId(slug);
      const list = await unwrap(
        client.GET("/api/v1/orgs/{org_id}/projects", { params: { path: { org_id: id } } }),
      );
      return list.map(toProject);
    },
    createProject: async (id, name, slug) =>
      toProject(
        await unwrap(
          client.POST("/api/v1/orgs/{org_id}/projects", {
            params: { path: { org_id: id } },
            body: { name, slug },
          }),
        ),
      ),
    project: async (orgSlug, slug) => {
      const id = await orgId(orgSlug);
      const list = await unwrap(
        client.GET("/api/v1/orgs/{org_id}/projects", { params: { path: { org_id: id } } }),
      );
      const found = list.find((p) => p.slug === slug);
      if (!found) throw notFound("The project was not found, or you do not have access to it.");
      const scans = await optional(workspace.scans(found.id), []);
      const latest = scans.find((s) => s.status === "done") ?? null;
      return {
        ...toProject(found),
        summary: latest
          ? `${String(scans.length)} scan${scans.length === 1 ? "" : "s"}, latest is scan ${String(latest.number)}`
          : "No scans yet",
        latest_scan: latest,
      };
    },

    updateProjectSettings: async (projectId, settings) =>
      toProject(
        await unwrap(
          client.PATCH("/api/v1/projects/{project_id}", {
            params: { path: { project_id: projectId } },
            body: { settings },
          }),
        ),
      ),

    renameProject: async (projectId, name) =>
      toProject(
        await unwrap(
          client.PATCH("/api/v1/projects/{project_id}", {
            params: { path: { project_id: projectId } },
            body: { name },
          }),
        ),
      ),
    deleteProject: async (projectId) => {
      await unwrap(
        client.DELETE("/api/v1/projects/{project_id}", {
          params: { path: { project_id: projectId } },
        }),
      );
    },

    /* ---- Scans and the workspace ---- */
    ...workspace,
    ...createDefinitionsSource(client),

    /* ---- Access and agent keys ---- */
    grants: grantRows,
    addGrant: async (projectId, subjectId, role) => {
      const subject = parseDirectoryId(subjectId);
      const current = await serverGrants(projectId);
      const rest = current.filter(
        (g) => !(g.subject_type === subject.subject_type && g.subject_id === subject.subject_id),
      );
      const saved = await putGrants(projectId, [...rest, { ...subject, role }]);
      const { members: m, teams: t } = await people(projectId);
      const added = saved.find(
        (g) => g.subject_type === subject.subject_type && g.subject_id === subject.subject_id,
      );
      if (!added) throw notFound("The new grant");
      return toGrant(added, m, t);
    },
    updateGrant: async (projectId, grantId, role) => {
      const current = await serverGrants(projectId);
      const target = current.find((g) => g.id === grantId);
      if (!target) throw notFound("That grant was not found. Reload the page.");
      const saved = await putGrants(
        projectId,
        current.map((g) => (g.id === grantId ? { ...g, role } : g)),
      );
      const { members: m, teams: t } = await people(projectId);
      const updated =
        saved.find(
          (g) => g.subject_type === target.subject_type && g.subject_id === target.subject_id,
        ) ?? target;
      return toGrant(updated, m, t);
    },
    removeGrant: async (projectId, grantId) => {
      await unwrap(
        client.DELETE("/api/v1/projects/{project_id}/grants/{grant_id}", {
          params: { path: { project_id: projectId, grant_id: grantId } },
        }),
      );
    },
    directory: async (projectId) => {
      const [{ members: m, teams: t }, list] = await Promise.all([
        people(projectId),
        serverGrants(projectId),
      ]);
      const granted = new Set(list.map((g) => directoryId(g.subject_type, g.subject_id)));
      const teamRows = t.map((team) => ({
        id: directoryId("team", team.id),
        label: team.name,
        detail: `${String(team.member_ids.length)} member${team.member_ids.length === 1 ? "" : "s"}`,
        subject_type: "team" as const,
      }));
      const userRows = m
        .filter((x) => x.role === "member")
        .map((x) => ({
          id: directoryId("user", x.user_id),
          label: displayName(x),
          detail: x.email,
          subject_type: "user" as const,
        }));
      return [...teamRows, ...userRows].filter((row) => !granted.has(row.id));
    },
    agentKeys: async (projectId) => {
      const [{ members: m }, keys] = await Promise.all([
        people(projectId),
        unwrap(
          client.GET("/api/v1/projects/{project_id}/agent-keys", {
            params: { path: { project_id: projectId } },
          }),
        ),
      ]);
      return keys.map((k) => toKey(k, m));
    },
    createAgentKey: async (
      projectId,
      name,
      expiresInDays = DEFAULT_KEY_DAYS,
      scopes = ["scan.submit"],
    ) => {
      const created = await unwrap(
        client.POST("/api/v1/projects/{project_id}/agent-keys", {
          params: { path: { project_id: projectId } },
          body: { name, expires_in_days: expiresInDays, scopes },
        }),
      );
      const { members: m } = await people(projectId);
      return { ...toKey(created.key, m), key: created.token };
    },
    stopAgentChanges: async (projectId, keyId) => {
      await unwrap(
        client.DELETE("/api/v1/projects/{project_id}/agent-keys/{key_id}/changes", {
          params: { path: { project_id: projectId, key_id: keyId } },
        }),
      );
    },
    revokeAgentKey: async (projectId, keyId) => {
      await unwrap(
        client.DELETE("/api/v1/projects/{project_id}/agent-keys/{key_id}", {
          params: { path: { project_id: projectId, key_id: keyId } },
        }),
      );
    },
    audit: async (projectId): Promise<AuditEvent[]> => {
      const { project, members: m } = await people(projectId);
      const [events, keys] = await Promise.all([
        optional(
          unwrap(
            client.GET("/api/v1/orgs/{org_id}/audit", {
              params: { path: { org_id: project.org_id }, query: { limit: 200 } },
            }),
          ),
          [] as ServerAuditEvent[],
        ),
        optional(
          unwrap(
            client.GET("/api/v1/projects/{project_id}/agent-keys", {
              params: { path: { project_id: projectId } },
            }),
          ),
          [] as AgentKeyOut[],
        ),
      ]);
      const keyIds = new Set(keys.map((k) => k.id));
      return events
        .filter(
          (e) =>
            (e.target_type === "project" && e.target_id === projectId) ||
            (e.target_type === "agent_key" && e.target_id !== null && keyIds.has(e.target_id)),
        )
        .slice(0, 20)
        .map((e) => {
          const actor = m.find((x) => x.user_id === e.actor_id);
          return {
            id: e.id,
            action: e.action,
            target: describeAudit(e),
            actor: actor ? displayName(actor) : e.actor_type,
            at: e.at,
          };
        });
    },
  };
}
