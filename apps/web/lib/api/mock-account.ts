/**
 * Mock-mode answers for sign-in, the account and organisation administration. State lives
 * in memory for the page's lifetime, so changes show up until a reload.
 */
import {
  MOCK_INVITE_TOKEN,
  MOCK_TOTP_SECRET,
  mockInvites,
  mockMembers,
  mockOrgAudit,
  mockOrgs,
  mockTeams,
} from "../mocks/org";
import {
  MOCK_PASSWORD,
  MOCK_RESET_TOKEN,
  MOCK_TOTP,
  mockAuthConfig,
  mockMe,
} from "../mocks/projects";
import { ApiError } from "./errors";
import type { ApiSource } from "./source";
import type { Invite, Member, OrgDetail, Session, Team } from "./types";

export const LATENCY = process.env.NODE_ENV === "test" ? 0 : 140;
export const delay = <T>(value: T, ms = LATENCY): Promise<T> =>
  new Promise((resolve) =>
    setTimeout(() => {
      resolve(structuredClone(value));
    }, ms),
  );

export const problem = (status: number, title: string, detail: string, code?: string) =>
  new ApiError({ type: "about:blank", title, status, detail, ...(code ? { code } : {}) });

const notFound = (what: string) => problem(404, "Not Found", `${what} was not found.`);

const me = structuredClone(mockMe);
const orgs: OrgDetail[] = structuredClone(mockOrgs);
const members = new Map<string, Member[]>([["org_atlas", structuredClone(mockMembers)]]);
const invites = new Map<string, Invite[]>([["org_atlas", structuredClone(mockInvites)]]);
const teams: Team[] = structuredClone(mockTeams);
let pendingTotp = false;
let signedIn = true;

const session = (): Session => ({
  user: {
    id: me.id,
    email: me.email,
    display_name: me.display_name,
    is_superadmin: me.is_superadmin,
    totp_enabled: me.totp_enabled,
  },
  csrf_token: "csrf_mock",
  mfa_enrolment_required: false,
});

const membersOf = (orgId: string): Member[] => {
  const list = members.get(orgId);
  if (list) return list;
  const fresh: Member[] = [
    {
      user_id: me.id,
      email: me.email,
      display_name: me.display_name,
      role: "admin",
      joined_at: "2026-12-01T09:00:00Z",
    },
  ];
  members.set(orgId, fresh);
  return fresh;
};

const invitesOf = (orgId: string): Invite[] => {
  const list = invites.get(orgId) ?? [];
  invites.set(orgId, list);
  return list;
};

const team = (teamId: string): Team => {
  const t = teams.find((x) => x.id === teamId);
  if (!t) throw notFound("The team");
  return t;
};

const ownerCount = (orgId: string) => membersOf(orgId).filter((m) => m.role === "owner").length;

type AccountSource = Pick<
  ApiSource,
  | "authConfig"
  | "login"
  | "verifyTotp"
  | "requestPasswordReset"
  | "checkPasswordReset"
  | "confirmPasswordReset"
  | "logout"
  | "me"
  | "changePassword"
  | "totpSetup"
  | "totpConfirm"
  | "totpDisable"
  | "acceptInvite"
  | "orgs"
  | "createOrg"
  | "org"
  | "updateOrg"
  | "members"
  | "addMember"
  | "changeMemberRole"
  | "removeMember"
  | "invites"
  | "createInvite"
  | "withdrawInvite"
  | "resendInvite"
  | "teams"
  | "createTeam"
  | "renameTeam"
  | "deleteTeam"
  | "addTeamMember"
  | "removeTeamMember"
  | "orgAudit"
  | "orgAuditActions"
>;

export const mockAccountSource: AccountSource = {
  authConfig: () => delay(mockAuthConfig),
  login: async (email, password) => {
    await delay(null, LATENCY * 3);
    if (password !== MOCK_PASSWORD) {
      throw problem(401, "Unauthorized", "The email or password is not correct.");
    }
    signedIn = true;
    return email.startsWith("totp@")
      ? { mfa_required: true as const, mfa_token: "mfa_mock" }
      : session();
  },
  verifyTotp: async (_token, code) => {
    await delay(null, LATENCY * 2);
    if (code !== MOCK_TOTP) throw problem(401, "Unauthorized", "The code is not correct.");
    signedIn = true;
    return session();
  },
  requestPasswordReset: async () => {
    await delay(null, LATENCY * 2);
  },
  checkPasswordReset: async (token) => {
    await delay(null);
    if (token !== MOCK_RESET_TOKEN) {
      throw problem(400, "Bad Request", "This reset link is invalid or has expired.");
    }
  },
  confirmPasswordReset: async (token, newPassword) => {
    await delay(null, LATENCY * 2);
    if (token !== MOCK_RESET_TOKEN) {
      throw problem(400, "Bad Request", "This reset link is invalid or has expired.");
    }
    if (newPassword.length < 12) {
      throw problem(422, "Unprocessable Content", "Use at least 12 characters.");
    }
    signedIn = false;
  },
  logout: async () => {
    signedIn = false;
    await delay(null);
  },
  me: async () => {
    if (!signedIn) throw problem(401, "Unauthorized", "Sign in to continue.");
    return delay({
      ...me,
      orgs: orgs.map(({ id, slug, name }) => ({
        id,
        slug,
        name,
        role: me.orgs.find((o) => o.id === id)?.role ?? "admin",
      })),
    });
  },
  changePassword: async (current, next) => {
    await delay(null, LATENCY * 2);
    if (current !== MOCK_PASSWORD) {
      throw problem(401, "Unauthorized", "The current password is not correct.");
    }
    if (next.length < 12) {
      throw problem(422, "Unprocessable Content", "Use at least 12 characters.");
    }
    return session();
  },
  totpSetup: async () => {
    if (me.totp_enabled) throw problem(409, "Conflict", "Two-factor authentication is already on.");
    pendingTotp = true;
    return delay({
      secret_uri: `otpauth://totp/Stackweight:${me.email}?secret=${MOCK_TOTP_SECRET}&issuer=Stackweight`,
      recovery_codes: ["7KQ2-M9XA", "P4DN-3VWE", "Z8HC-62RT", "B5LJ-YQ7U", "E3MF-K9SN"],
    });
  },
  totpConfirm: async (code) => {
    if (!pendingTotp || code !== MOCK_TOTP) {
      throw problem(400, "Bad Request", "The code is not correct.");
    }
    pendingTotp = false;
    me.totp_enabled = true;
    return delay(session());
  },
  totpDisable: async (code) => {
    if (code !== MOCK_TOTP) throw problem(400, "Bad Request", "The code is not correct.");
    me.totp_enabled = false;
    await delay(null);
  },
  acceptInvite: async (token, account) => {
    await delay(null, LATENCY * 2);
    if (token !== MOCK_INVITE_TOKEN) {
      throw problem(404, "Not Found", "The invitation does not exist, was used or has expired.");
    }
    if (!signedIn && !account) {
      throw problem(
        422,
        "Unprocessable Content",
        "Choose a password to create your account.",
        "password_required",
      );
    }
    signedIn = true;
    return { org_id: "org_atlas", role: "member", session: account ? session() : null };
  },

  orgs: () => delay(me.orgs),
  createOrg: async (name, slug) => {
    if (orgs.some((o) => o.slug === slug)) {
      throw problem(409, "Conflict", "An organisation with this slug exists. Choose another.");
    }
    const base = mockOrgs[0];
    if (!base) throw notFound("The organisation");
    const org: OrgDetail = {
      ...structuredClone(base),
      id: `org_${slug}`,
      name,
      slug,
      created_at: new Date().toISOString(),
    };
    orgs.push(org);
    me.orgs.push({ id: org.id, slug, name, role: "owner" });
    return delay(org);
  },
  org: async (slug) => {
    const org = orgs.find((o) => o.slug === slug);
    if (!org) throw notFound("The organisation");
    return delay(org);
  },
  updateOrg: async (orgId, patch) => {
    const org = orgs.find((o) => o.id === orgId);
    if (!org) throw notFound("The organisation");
    if (patch.name) org.name = patch.name;
    if (patch.settings) Object.assign(org.settings, patch.settings);
    return delay(org);
  },
  members: (orgId) => delay(membersOf(orgId)),
  addMember: async (orgId, email, role) => {
    const list = membersOf(orgId);
    if (list.some((m) => m.email === email)) {
      throw problem(409, "Conflict", "This person is already a member.");
    }
    if (!email.endsWith("@atlas.example")) {
      throw problem(
        422,
        "Unprocessable Content",
        "No account uses that email. Send an invitation instead.",
        "no_such_user",
      );
    }
    const member: Member = {
      user_id: `usr_${email.split("@")[0] ?? "new"}`,
      email,
      display_name: null,
      role,
      joined_at: new Date().toISOString(),
    };
    list.push(member);
    return delay(member);
  },
  changeMemberRole: async (orgId, userId, role) => {
    const m = membersOf(orgId).find((x) => x.user_id === userId);
    if (!m) throw notFound("The member");
    if (m.role === "owner" && role !== "owner" && ownerCount(orgId) === 1) {
      throw problem(409, "Conflict", "The organisation needs at least one owner.");
    }
    m.role = role;
    return delay(m);
  },
  removeMember: async (orgId, userId) => {
    const list = membersOf(orgId);
    const i = list.findIndex((x) => x.user_id === userId);
    if (i < 0) throw notFound("The member");
    if (list[i]?.role === "owner" && ownerCount(orgId) === 1) {
      throw problem(409, "Conflict", "The organisation needs at least one owner.");
    }
    list.splice(i, 1);
    await delay(null);
  },
  invites: (orgId) => delay(invitesOf(orgId)),
  createInvite: async (orgId, email, role) => {
    const now = Date.now();
    const invite: Invite = {
      id: `inv_${String(now)}`,
      email,
      role,
      created_at: new Date(now).toISOString(),
      expires_at: new Date(now + 7 * 86_400_000).toISOString(),
      created_by: me.id,
    };
    invitesOf(orgId).unshift(invite);
    const origin =
      typeof window === "undefined" ? "https://stackweight.example" : window.location.origin;
    return delay({ invite, link: `${origin}/invite/${MOCK_INVITE_TOKEN}`, emailed: false });
  },
  withdrawInvite: async (orgId, inviteId) => {
    const list = invitesOf(orgId);
    const i = list.findIndex((x) => x.id === inviteId);
    if (i >= 0) list.splice(i, 1);
    await delay(null);
  },
  resendInvite: async (orgId, inviteId) => {
    const invite = invitesOf(orgId).find((x) => x.id === inviteId);
    if (!invite) throw notFound("The invitation");
    invite.expires_at = new Date(Date.now() + 7 * 86_400_000).toISOString();
    const origin =
      typeof window === "undefined" ? "https://stackweight.example" : window.location.origin;
    return delay({
      invite: { ...invite },
      link: `${origin}/invite/${MOCK_INVITE_TOKEN}`,
      emailed: false,
    });
  },
  teams: (orgId) => delay(teams.filter((t) => t.org_id === orgId)),
  createTeam: async (orgId, name) => {
    const t: Team = {
      id: `team_${String(Date.now())}`,
      org_id: orgId,
      name,
      member_ids: [],
      created_at: new Date().toISOString(),
    };
    teams.push(t);
    return delay(t);
  },
  renameTeam: async (teamId, name) => {
    const t = team(teamId);
    t.name = name;
    return delay(t);
  },
  deleteTeam: async (teamId) => {
    const i = teams.findIndex((x) => x.id === teamId);
    if (i >= 0) teams.splice(i, 1);
    await delay(null);
  },
  addTeamMember: async (teamId, userId) => {
    const t = team(teamId);
    if (!t.member_ids.includes(userId)) t.member_ids.push(userId);
    return delay(t);
  },
  removeTeamMember: async (teamId, userId) => {
    const t = team(teamId);
    t.member_ids = t.member_ids.filter((id) => id !== userId);
    await delay(null);
  },
  orgAudit: (orgId, filter) =>
    delay(
      (orgId === "org_atlas" ? mockOrgAudit : [])
        .filter((e) => !filter.actor_id || e.actor_id === filter.actor_id)
        .filter((e) => !filter.action || e.action === filter.action)
        .filter((e) => !filter.action_prefix || e.action.startsWith(filter.action_prefix))
        .filter((e) => !filter.target_type || e.target_type === filter.target_type)
        .filter((e) => !filter.after || e.at > filter.after)
        .filter((e) => !filter.before || e.at < filter.before)
        .filter((_, i, list) => {
          if (!filter.before_id) return true;
          const at = list.findIndex((x) => x.id === filter.before_id);
          return at < 0 || i > at;
        })
        .slice(0, filter.limit ?? 100),
    ),
  orgAuditActions: (orgId) =>
    delay([...new Set((orgId === "org_atlas" ? mockOrgAudit : []).map((e) => e.action))].sort()),
};
