/**
 * Instance administration for superadmins: price snapshot status, refresh and import, every
 * user and every organisation. Pricing calls `GET /pricing/status`, `POST /pricing/refresh`
 * and `POST /pricing/import`; users and organisations call `GET /admin/users`,
 * `PATCH /admin/users/{user_id}` and `GET /admin/orgs`; mail calls `GET /admin/mail` and
 * `POST /admin/mail/test`, and the instance log `GET /admin/audit`.
 */
import type { Client } from "openapi-fetch";
import { MOCK_MODE } from "../env";
import { unwrap, type ApiClient } from "./client";
import { ApiError } from "./errors";
import { mockStartPull } from "../mocks/prices";
import { delay, problem } from "./mock-account";
import { sideClient } from "./side-client";
import type { PricedProvider } from "../providers";
import type { Schema } from "./paths";
import type { Problem } from "./types";

/*
 * The pricing schemas, as in openapi.json (ProviderStatusOut, SnapshotOut, QueuedOut),
 * written out here; they can move to Schema<...> from lib/api/paths.ts.
 */
export type Provider = PricedProvider;

export interface Snapshot {
  id: string;
  provider: string;
  status: "building" | "active" | "superseded" | "failed";
  source: string;
  started_at: string;
  activated_at: string | null;
  row_count: number;
}

export interface ProviderStatus {
  provider: Provider;
  /** The snapshot prices are answered from. */
  active: Snapshot | null;
  /** The latest load attempt, which may still be building or may have failed. */
  latest: Snapshot | null;
}

export interface Queued {
  job_ids: string[];
}

type Err = { content: { "application/problem+json": Problem } };
interface PricingPaths {
  "/api/v1/pricing/status": {
    get: {
      responses: { 200: { content: { "application/json": ProviderStatus[] } }; 401: Err; 403: Err };
    };
  };
  "/api/v1/pricing/refresh": {
    post: {
      requestBody: { content: { "application/json": { providers: Provider[]; force?: boolean } } };
      responses: { 202: { content: { "application/json": Queued } }; 401: Err; 403: Err; 422: Err };
    };
  };
  "/api/v1/pricing/import": {
    post: {
      parameters: { query?: { force?: boolean } };
      requestBody: { content: { "application/gzip": Blob } };
      responses: {
        202: { content: { "application/json": Queued } };
        401: Err;
        403: Err;
        413: Err;
        415: Err;
        422: Err;
      };
    };
  };
}

/** A user as an instance administrator sees them; `orgs` holds organisation slugs. */
export type InstanceUser = Schema<"InstanceUserOut">;
/** What `PATCH /admin/users/{user_id}` can change. Fields left out keep their value. */
export type InstanceUserUpdate = Schema<"InstanceUserUpdateIn">;
/** An organisation with its member and project counts. */
export type InstanceOrg = Schema<"InstanceOrgOut">;

/** How this server sends mail (GET /admin/mail). */
export type MailStatus = Schema<"MailStatusOut">;
/** The outcome of a test message (POST /admin/mail/test). */
export type MailTestResult = Schema<"MailTestOut">;
export type InstanceAuditEvent = Schema<"AuditEventOut">;
export type ScannerKey = Schema<"AgentKeyOut">;
export type NewScannerKey = Schema<"AgentKeyCreatedOut">;

export interface AdminSource {
  mailStatus(): Promise<MailStatus>;
  /** Sends a test message to `to`, or to the caller when it is left out. */
  sendTestMail(to?: string): Promise<MailTestResult>;
  /** Instance-wide audit events, newest first. */
  audit(filter: {
    action_prefix?: string;
    before_id?: string;
    limit?: number;
  }): Promise<InstanceAuditEvent[]>;
  pricingStatus(): Promise<ProviderStatus[]>;
  refreshPricing(providers: Provider[], force: boolean): Promise<Queued>;
  /** Uploads a gzip snapshot written by `stackweight pricing snapshot`. */
  importPricing(file: Blob, force: boolean): Promise<Queued>;
  users(): Promise<InstanceUser[]>;
  /** Disable or enable an account, or grant or revoke instance administration. */
  updateUser(id: string, change: InstanceUserUpdate): Promise<InstanceUser>;
  orgs(): Promise<InstanceOrg[]>;
  /** The keys of scanners that work for every project with a sign-in of its own. */
  scannerKeys(): Promise<ScannerKey[]>;
  createScannerKey(name: string): Promise<NewScannerKey>;
  revokeScannerKey(id: string): Promise<void>;
}

export const MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024;

export function createHttpAdminSource(base: () => ApiClient): AdminSource {
  const client = () => base() as unknown as Client<PricingPaths>;
  return {
    pricingStatus: () => unwrap(client().GET("/api/v1/pricing/status")),
    refreshPricing: (providers, force) =>
      unwrap(client().POST("/api/v1/pricing/refresh", { body: { providers, force } })),
    importPricing: (file, force) =>
      unwrap(
        client().POST("/api/v1/pricing/import", {
          params: { query: { force } },
          body: file,
          bodySerializer: (b: Blob) => b,
          headers: { "Content-Type": "application/gzip" },
        }),
      ),
    users: () => unwrap(base().GET("/api/v1/admin/users")),
    updateUser: (id, change) =>
      unwrap(
        base().PATCH("/api/v1/admin/users/{user_id}", {
          params: { path: { user_id: id } },
          body: change,
        }),
      ),
    orgs: () => unwrap(base().GET("/api/v1/admin/orgs")),
    mailStatus: () => unwrap(base().GET("/api/v1/admin/mail")),
    sendTestMail: (to) =>
      unwrap(base().POST("/api/v1/admin/mail/test", { body: to ? { to } : {} })),
    scannerKeys: () => unwrap(base().GET("/api/v1/admin/scanner-keys")),
    createScannerKey: (name) =>
      unwrap(base().POST("/api/v1/admin/scanner-keys", { body: { name, expires_in_days: 365 } })),
    revokeScannerKey: async (id) => {
      await unwrap(
        base().DELETE("/api/v1/admin/scanner-keys/{key_id}", { params: { path: { key_id: id } } }),
      );
    },
    audit: (filter) => unwrap(base().GET("/api/v1/admin/audit", { params: { query: filter } })),
  };
}

const at = (iso: string) => iso;

function snapshot(
  provider: Provider,
  id: string,
  status: Snapshot["status"],
  started: string,
  rows: number,
  source = "download",
): Snapshot {
  return {
    id,
    provider,
    status,
    source,
    started_at: at(started),
    activated_at: status === "active" || status === "superseded" ? at(started) : null,
    row_count: rows,
  };
}

/** MOCK FIXTURE. Row counts only; mock mode has no prices. */
function mockStatus(): ProviderStatus[] {
  const aws = snapshot(
    "aws",
    "6f1d0c52-6a5b-4a0e-9d4d-0b1e2a3c4d01",
    "active",
    "2026-12-20T02:10:00Z",
    412_806,
  );
  const azure = snapshot(
    "azure",
    "6f1d0c52-6a5b-4a0e-9d4d-0b1e2a3c4d02",
    "active",
    "2026-12-20T02:24:00Z",
    188_341,
  );
  const gcpActive = snapshot(
    "gcp",
    "6f1d0c52-6a5b-4a0e-9d4d-0b1e2a3c4d03",
    "active",
    "2026-12-18T02:05:00Z",
    96_220,
  );
  const gcpFailed = snapshot(
    "gcp",
    "6f1d0c52-6a5b-4a0e-9d4d-0b1e2a3c4d04",
    "failed",
    "2026-12-20T02:31:00Z",
    51_007,
  );
  return [
    { provider: "aws", active: aws, latest: aws },
    { provider: "azure", active: azure, latest: azure },
    { provider: "gcp", active: gcpActive, latest: gcpFailed },
  ];
}

/** MOCK FIXTURE. */
const mockUsers: InstanceUser[] = [
  {
    id: "usr_cj",
    email: "cj@atlas.example",
    display_name: "CJ",
    is_superadmin: true,
    totp_enabled: true,
    orgs: ["atlas-team", "homelab"],
    disabled: false,
    disabled_at: null,
    created_at: "2026-09-02T10:00:00Z",
  },
  {
    id: "usr_mira",
    email: "mira@atlas.example",
    display_name: "Mira Patel",
    is_superadmin: false,
    totp_enabled: true,
    orgs: ["atlas-team"],
    disabled: false,
    disabled_at: null,
    created_at: "2026-10-14T08:30:00Z",
  },
  {
    id: "usr_tomas",
    email: "tomas@atlas.example",
    display_name: "Tomás Reyes",
    is_superadmin: false,
    totp_enabled: false,
    orgs: ["atlas-team"],
    disabled: false,
    disabled_at: null,
    created_at: "2026-11-03T12:15:00Z",
  },
  {
    id: "usr_ops",
    email: "ops-bot@homelab.example",
    display_name: null,
    is_superadmin: false,
    totp_enabled: false,
    orgs: ["homelab"],
    disabled: true,
    disabled_at: "2026-12-01T09:00:00Z",
    created_at: "2026-09-20T18:45:00Z",
  },
];

/** MOCK FIXTURE. */
const mockOrgs: InstanceOrg[] = [
  {
    id: "org_atlas",
    name: "Atlas team",
    slug: "atlas-team",
    created_at: "2026-09-02T10:05:00Z",
    member_count: 3,
    project_count: 4,
  },
  {
    id: "org_homelab",
    name: "Homelab",
    slug: "homelab",
    created_at: "2026-09-20T18:40:00Z",
    member_count: 2,
    project_count: 1,
  },
];

/** The signed-in user in mock mode, as in lib/mocks/projects.ts. */
const MOCK_SELF = "usr_cj";

export function createMockAdminSource(): AdminSource {
  let status = mockStatus();
  let users = structuredClone(mockUsers);
  let scanners: ScannerKey[] = [];
  let job = 0;
  const queued = (n: number): Queued => ({
    job_ids: Array.from({ length: n }, () => `job_${String(++job).padStart(4, "0")}`),
  });
  return {
    pricingStatus: () => delay(status),
    refreshPricing: (providers) => {
      if (!providers.length)
        return Promise.reject(
          new ApiError({
            type: "about:blank",
            title: "Unprocessable",
            status: 422,
            detail: "Choose at least one provider.",
          }),
        );
      const started = new Date().toISOString();
      mockStartPull(providers);
      status = status.map((s) =>
        providers.includes(s.provider)
          ? { ...s, latest: snapshot(s.provider, crypto.randomUUID(), "building", started, 0) }
          : s,
      );
      return delay(queued(providers.length));
    },
    importPricing: (file) => {
      if (file.size > MAX_SNAPSHOT_BYTES)
        return Promise.reject(
          new ApiError({
            type: "about:blank",
            title: "Payload Too Large",
            status: 413,
            detail: "The file is too large.",
          }),
        );
      return delay(queued(1));
    },
    users: () => delay(users),
    updateUser: (id, change) => {
      const user = users.find((u) => u.id === id);
      if (!user) return Promise.reject(problem(404, "Not Found", "No user has that id."));
      const disabling = change.disabled === true && !user.disabled;
      const revoking = change.is_superadmin === false && user.is_superadmin;
      if (disabling && id === MOCK_SELF)
        return Promise.reject(
          problem(409, "Conflict", "You cannot disable your own account.", "cannot_disable_self"),
        );
      const activeAdmins = users.filter((u) => u.is_superadmin && !u.disabled);
      if (
        (disabling || revoking) &&
        user.is_superadmin &&
        !user.disabled &&
        activeAdmins.length <= 1
      )
        return Promise.reject(
          problem(
            409,
            "Conflict",
            "The instance needs at least one enabled superadmin. Give someone else instance administration first.",
            "last_superadmin",
          ),
        );
      const next: InstanceUser = {
        ...user,
        ...(change.disabled == null
          ? {}
          : {
              disabled: change.disabled,
              disabled_at: change.disabled ? (user.disabled_at ?? new Date().toISOString()) : null,
            }),
        ...(change.is_superadmin == null ? {} : { is_superadmin: change.is_superadmin }),
      };
      users = users.map((u) => (u.id === id ? next : u));
      return delay(next);
    },
    orgs: () => delay(mockOrgs),
    scannerKeys: () => delay(scanners),
    createScannerKey: (name) => {
      const at = Date.now();
      const key: ScannerKey = {
        id: crypto.randomUUID(),
        name,
        prefix: "swk_00000000_mock",
        scopes: ["security.scan"],
        personal: false,
        created_by: MOCK_SELF,
        created_at: new Date(at).toISOString(),
        expires_at: new Date(at + 365 * 86_400_000).toISOString(),
        last_used_at: null,
        last_used_ip: null,
        revoked_at: null,
      };
      scanners = [...scanners, key];
      return delay({ key, token: "swk_00000000_mock_only_in_memory" });
    },
    revokeScannerKey: (id) => {
      const revoked_at = new Date().toISOString();
      scanners = scanners.map((k) => (k.id === id ? { ...k, revoked_at } : k));
      return delay(undefined);
    },
    mailStatus: () =>
      delay({
        provider: "resend",
        enabled: true,
        sender: "Stackweight <stackweight@atlas.example>",
        smtp_host: null,
        smtp_port: null,
        smtp_security: null,
        password_reset: true,
      }),
    sendTestMail: async (to) => {
      await delay(null, 400);
      const address = to ?? "cj@atlas.example";
      if (address.endsWith("@bounce.example"))
        return {
          sent: false,
          provider: "resend",
          to: address,
          error: "Resend refused the message: the address bounced.",
        };
      return { sent: true, provider: "resend", to: address, error: null };
    },
    audit: (filter) =>
      delay(
        MOCK_INSTANCE_AUDIT.filter(
          (e) =>
            !filter.action_prefix ||
            filter.action_prefix.split(",").some((p) => e.action.startsWith(p)),
        )
          .filter((_, i, list) => {
            if (!filter.before_id) return true;
            const at = list.findIndex((x) => x.id === filter.before_id);
            return at < 0 || i > at;
          })
          .slice(0, filter.limit ?? 100),
      ),
  };
}

/** MOCK FIXTURE. Instance events: administration, password resets and mail tests. */
const MOCK_INSTANCE_AUDIT: InstanceAuditEvent[] = [
  {
    id: "iev_4",
    at: "2026-12-19T09:12:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "instance.mail.tested",
    target_type: "mail",
    target_id: null,
    data: { to: "cj@atlas.example", sent: true },
    ip: "10.20.4.9",
    user_agent: null,
  },
  {
    id: "iev_3",
    at: "2026-12-18T16:40:00Z",
    actor_type: "user",
    actor_id: "usr_priya",
    actor_email: "priya@atlas.example",
    actor_name: "Priya N",
    action: "password_reset.completed",
    target_type: "user",
    target_id: "usr_priya",
    data: {},
    ip: "10.20.4.12",
    user_agent: null,
  },
  {
    id: "iev_2",
    at: "2026-12-15T11:05:00Z",
    actor_type: "user",
    actor_id: "usr_cj",
    actor_email: "cj@atlas.example",
    actor_name: "CJ",
    action: "instance.user.updated",
    target_type: "user",
    target_id: "usr_dev",
    data: { email: "dev@atlas.example", disabled: false },
    ip: "10.20.4.9",
    user_agent: null,
  },
  {
    id: "iev_1",
    at: "2026-12-10T08:00:00Z",
    actor_type: "system",
    actor_id: null,
    actor_email: null,
    actor_name: null,
    action: "pricing.snapshot.imported",
    target_type: "pricing",
    target_id: null,
    data: { provider: "aws" },
    ip: null,
    user_agent: null,
  },
];

export const admin: AdminSource = MOCK_MODE
  ? createMockAdminSource()
  : createHttpAdminSource(sideClient);
