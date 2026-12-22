/** MOCK FIXTURE. Access grants, agent keys and recent audit events for dating-app. */
import type { AgentKey, AuditEvent, Grant } from "../api/types";

export const mockGrants: Grant[] = [
  {
    id: "g0",
    subject_type: "org_role",
    label: "Organisation owners and admins",
    detail: "CJ, Priya N",
    role: "maintainer",
    implicit: true,
    granted_at: null,
    granted_by: null,
  },
  {
    id: "g1",
    subject_type: "team",
    label: "Platform team",
    detail: "4 members",
    role: "maintainer",
    implicit: false,
    granted_at: "2026-12-09T10:00:00Z",
    granted_by: "CJ",
  },
  {
    id: "g2",
    subject_type: "team",
    label: "Backend team",
    detail: "7 members",
    role: "editor",
    implicit: false,
    granted_at: "2026-12-09T10:00:00Z",
    granted_by: "CJ",
  },
  {
    id: "g3",
    subject_type: "team",
    label: "Finance",
    detail: "2 members",
    role: "viewer",
    implicit: false,
    granted_at: "2026-12-10T10:00:00Z",
    granted_by: "Priya N",
  },
  {
    id: "g4",
    subject_type: "user",
    label: "Asha R",
    detail: "asha@atlas.example",
    role: "editor",
    implicit: false,
    granted_at: "2026-12-12T10:00:00Z",
    granted_by: "CJ",
  },
];

export const mockDirectory = [
  { id: "t_sec", label: "Security team", detail: "3 members", subject_type: "team" as const },
  { id: "u_dev", label: "Dev K", detail: "dev@atlas.example", subject_type: "user" as const },
  { id: "u_mira", label: "Mira S", detail: "mira@atlas.example", subject_type: "user" as const },
];

export const mockAgentKeys: AgentKey[] = [
  {
    id: "k1",
    name: "ci-runner",
    prefix: "swk_7f3a_K2P",
    expires_at: "2027-02-02T00:00:00Z",
    revoked_at: null,
    last_used_at: "2026-12-19T09:00:00Z",
    last_used_ip: "10.20.4.17",
    created_by: "CJ",
    scopes: ["results.read", "scan.submit"],
  },
  {
    id: "k3",
    name: "homelab-old",
    prefix: "swk_7f3a_9MD",
    expires_at: "2027-01-10T00:00:00Z",
    revoked_at: "2026-12-03T00:00:00Z",
    last_used_at: "2026-11-29T00:00:00Z",
    last_used_ip: "192.168.1.40",
    created_by: "Dev K",
    scopes: ["scan.submit"],
  },
];

export const mockAudit: AuditEvent[] = [
  {
    id: "a1",
    action: "project.grant.added",
    target: "Asha R as editor",
    actor: "CJ",
    at: "2026-12-12T10:00:00Z",
  },
  {
    id: "a2",
    action: "agentkey.revoked",
    target: "homelab-old",
    actor: "CJ",
    at: "2026-12-03T10:00:00Z",
  },
];
