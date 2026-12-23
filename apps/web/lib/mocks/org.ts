/** MOCK FIXTURE. Organisation detail, members, invitations, teams and audit for atlas-team. */
import type { Invite, Member, OrgDetail, Permission, ServerAuditEvent, Team } from "../api/types";

const ORG_ADMIN: Permission[] = [
  "org.read",
  "org.settings.update",
  "org.members.manage",
  "org.teams.manage",
  "org.audit.read",
  "project.create",
];

export const mockOrgs: OrgDetail[] = [
  {
    id: "org_atlas",
    name: "atlas-team",
    slug: "atlas-team",
    created_at: "2026-11-02T09:00:00Z",
    settings: {
      members_can_create_projects: false,
      require_mfa: false,
      allow_sso_signup: false,
      display_currency: "USD",
      fx_rate: null,
      fx_date: null,
      ai_explanations: true,
    },
    my_permissions: [...ORG_ADMIN, "org.owners.manage", "org.delete"],
  },
  {
    id: "org_lab",
    name: "homelab",
    slug: "homelab",
    created_at: "2026-12-01T09:00:00Z",
    settings: {
      members_can_create_projects: true,
      require_mfa: false,
      allow_sso_signup: false,
      display_currency: "INR",
      fx_rate: "83.10",
      fx_date: "2026-12-18",
      ai_explanations: false,
    },
    my_permissions: ORG_ADMIN,
  },
];

export const mockMembers: Member[] = [
  {
    user_id: "usr_cj",
    email: "cj@atlas.example",
    display_name: "CJ",
    role: "owner",
    joined_at: "2026-11-02T09:00:00Z",
  },
  {
    user_id: "usr_priya",
    email: "priya@atlas.example",
    display_name: "Priya N",
    role: "admin",
    joined_at: "2026-11-03T09:00:00Z",
  },
  {
    user_id: "usr_asha",
    email: "asha@atlas.example",
    display_name: "Asha R",
    role: "member",
    joined_at: "2026-11-10T09:00:00Z",
  },
  {
    user_id: "usr_dev",
    email: "dev@atlas.example",
    display_name: "Dev K",
    role: "member",
    joined_at: "2026-11-12T09:00:00Z",
  },
  {
    user_id: "usr_mira",
    email: "mira@atlas.example",
    display_name: "Mira S",
    role: "member",
    joined_at: "2026-12-01T09:00:00Z",
  },
];

export const mockInvites: Invite[] = [
  {
    id: "inv_1",
    email: "rohan@atlas.example",
    role: "member",
    created_at: "2026-12-17T08:30:00Z",
    expires_at: "2026-12-24T08:30:00Z",
    created_by: "usr_cj",
  },
  {
    id: "inv_2",
    email: "sam@contractor.example",
    role: "member",
    created_at: "2026-12-01T10:00:00Z",
    expires_at: "2026-12-08T10:00:00Z",
    created_by: "usr_priya",
  },
];

export const mockTeams: Team[] = [
  {
    id: "team_platform",
    org_id: "org_atlas",
    name: "Platform team",
    member_ids: ["usr_cj", "usr_priya", "usr_dev"],
    created_at: "2026-11-05T09:00:00Z",
  },
  {
    id: "team_backend",
    org_id: "org_atlas",
    name: "Backend team",
    member_ids: ["usr_asha", "usr_dev", "usr_mira"],
    created_at: "2026-11-06T09:00:00Z",
  },
  {
    id: "team_finance",
    org_id: "org_atlas",
    name: "Finance",
    member_ids: ["usr_priya"],
    created_at: "2026-11-07T09:00:00Z",
  },
];

export const mockOrgAudit: ServerAuditEvent[] = [
  {
    id: "ev_5",
    at: "2026-12-17T08:30:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "invite.created",
    target_type: "invite",
    target_id: "inv_1",
    data: { email: "rohan@atlas.example", role: "member" },
    ip: "10.20.4.9",
    user_agent: null,
  },
  {
    id: "ev_4",
    at: "2026-12-12T10:00:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "project.grants.replaced",
    target_type: "project",
    target_id: "prj_7f3a",
    data: {},
    ip: "10.20.4.9",
    user_agent: null,
  },
  {
    id: "ev_3",
    at: "2026-12-01T09:00:00Z",
    actor_type: "user",
    actor_id: "usr_priya",
    actor_email: "priya@atlas.example",
    actor_name: "Priya N",
    action: "org.member.added",
    target_type: "user",
    target_id: "usr_mira",
    data: { email: "mira@atlas.example", role: "member" },
    ip: "10.20.4.12",
    user_agent: null,
  },
  {
    id: "ev_2",
    at: "2026-11-12T09:00:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "team.member.added",
    target_type: "team",
    target_id: "team_platform",
    data: { user_id: "usr_dev" },
    ip: "10.20.4.9",
    user_agent: null,
  },
  {
    id: "ev_1",
    at: "2026-11-03T09:00:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "org.member.role_changed",
    target_type: "user",
    target_id: "usr_priya",
    data: { role: "admin" },
    ip: "10.20.4.9",
    user_agent: null,
  },
];

/** Mock invitation link token: /invite/inv-mock-token-0001 accepts; anything else is expired. */
export const MOCK_INVITE_TOKEN = "inv-mock-token-0001";
export const MOCK_TOTP_SECRET = "JBSWY3DPEHPK3PXP";
