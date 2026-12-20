/**
 * Instance administration for superadmins: price snapshot status, refresh and import, and
 * the user list. Pricing calls the server (`GET /pricing/status`, `POST /pricing/refresh`,
 * `POST /pricing/import`); the server has no user list endpoint yet, so `users` rejects with
 * ApiNotWiredError over HTTP.
 */
import type { Client } from "openapi-fetch";
import { MOCK_MODE } from "../env";
import { unwrap, type ApiClient } from "./client";
import { ApiError, ApiNotWiredError } from "./errors";
import { delay } from "./mock-account";
import { sideClient } from "./side-client";
import type { Problem } from "./types";

/*
 * The pricing schemas, as in openapi.json (ProviderStatusOut, SnapshotOut, QueuedOut). The
 * interim generated types in schema.interim.d.ts predate these routes, so they are written
 * out here; switch to Schema<...> when the types are regenerated.
 */
export type Provider = "aws" | "azure" | "gcp";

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

export interface InstanceUser {
  id: string;
  email: string;
  display_name: string | null;
  is_superadmin: boolean;
  totp_enabled: boolean;
  /** Organisation slugs the user belongs to. */
  orgs: string[];
  disabled: boolean;
  last_seen_at: string | null;
}

export interface AdminSource {
  pricingStatus(): Promise<ProviderStatus[]>;
  refreshPricing(providers: Provider[], force: boolean): Promise<Queued>;
  /** Uploads a gzip snapshot written by `stackweight pricing snapshot`. */
  importPricing(file: Blob, force: boolean): Promise<Queued>;
  users(): Promise<InstanceUser[]>;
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
    users: () => Promise.reject(new ApiNotWiredError("the instance user list")),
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
    last_seen_at: "2026-12-20T21:40:00Z",
  },
  {
    id: "usr_mira",
    email: "mira@atlas.example",
    display_name: "Mira Patel",
    is_superadmin: false,
    totp_enabled: true,
    orgs: ["atlas-team"],
    disabled: false,
    last_seen_at: "2026-12-20T16:05:00Z",
  },
  {
    id: "usr_tomas",
    email: "tomas@atlas.example",
    display_name: "Tomás Reyes",
    is_superadmin: false,
    totp_enabled: false,
    orgs: ["atlas-team"],
    disabled: false,
    last_seen_at: "2026-12-17T09:12:00Z",
  },
  {
    id: "usr_ops",
    email: "ops-bot@homelab.example",
    display_name: null,
    is_superadmin: false,
    totp_enabled: false,
    orgs: ["homelab"],
    disabled: true,
    last_seen_at: null,
  },
];

export function createMockAdminSource(): AdminSource {
  let status = mockStatus();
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
    users: () => delay(mockUsers),
  };
}

export const admin: AdminSource = MOCK_MODE
  ? createMockAdminSource()
  : createHttpAdminSource(sideClient);
