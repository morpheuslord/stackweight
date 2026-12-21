/**
 * Settings and API helpers for end-to-end runs against a running stack.
 *
 * Variables (tools/ci/compose-e2e.sh sets all of them):
 * - STACKWEIGHT_E2E_BASE_URL: where the web app and /api/v1 are served from one origin,
 *   such as Caddy at https://localhost:19443. Unset means mock mode.
 * - STACKWEIGHT_E2E_EMAIL: an instance administrator with no organisation yet; the smoke
 *   test creates its organisation through the sign-up screen.
 * - STACKWEIGHT_E2E_RBAC_EMAIL: a second instance administrator; the global setup signs in
 *   as this one to build the organisation, project, scan and invited users for rbac.spec.ts.
 * - STACKWEIGHT_E2E_PASSWORD: the password of both administrators.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { APIRequestContext, APIResponse } from "@playwright/test";
import { zip } from "../../zip";

export const STACK_URL = process.env.STACKWEIGHT_E2E_BASE_URL ?? "";
export const LIVE = STACK_URL !== "";
export const ADMIN_EMAIL = process.env.STACKWEIGHT_E2E_EMAIL ?? "e2e-admin@example.com";
export const RBAC_ADMIN_EMAIL = process.env.STACKWEIGHT_E2E_RBAC_EMAIL ?? "e2e-rbac@example.com";
export const ADMIN_PASSWORD = process.env.STACKWEIGHT_E2E_PASSWORD ?? "";

/** The variable the global setup fills with the JSON of a {@link World}. */
export const WORLD_VARIABLE = "STACKWEIGHT_E2E_WORLD";

export type RoleName = "viewer" | "editor" | "maintainer" | "orgAdmin";

/** What the global setup built for the RBAC tests. */
export interface World {
  org: { id: string; slug: string };
  project: { id: string; slug: string };
  scanId: string;
  /** Password of every invited account. */
  password: string;
  users: Record<RoleName, { id: string; email: string }>;
}

/** The world built by the global setup; only defined against a stack. */
export function world(): World {
  const raw = process.env[WORLD_VARIABLE];
  if (!raw) throw new Error(`${WORLD_VARIABLE} is not set; did the global setup run?`);
  return JSON.parse(raw) as World;
}

const FIXTURE = join(
  import.meta.dirname,
  "../../../../../packages/core/tests/fixtures/stacks/terraform/aws_dating_app",
);

/** The Terraform dating-app fixture stack as a zip archive. */
export function fixtureArchive(): Buffer {
  const files = readdirSync(FIXTURE)
    .filter((n) => n.endsWith(".tf") || n.endsWith(".tfvars"))
    .sort()
    .map((name) => ({ name, data: readFileSync(join(FIXTURE, name)) }));
  return zip(files);
}

/**
 * Calls the API as one signed-in user. Unsafe methods carry the CSRF token from the
 * session's `sw_csrf` cookie, as the web app does.
 */
export class Api {
  private constructor(private readonly ctx: APIRequestContext) {}

  /** Signs in with email and password; fails the test when the server refuses. */
  static async signIn(ctx: APIRequestContext, email: string, password: string): Promise<Api> {
    const res = await ctx.post("/api/v1/auth/login", { data: { email, password } });
    await expectOk(res, `sign in as ${email}`);
    return new Api(ctx);
  }

  /** Sends one request and returns the response, whatever its status. */
  async raw(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options: { data?: unknown; body?: Buffer; contentType?: string } = {},
  ): Promise<APIResponse> {
    const headers: Record<string, string> = {};
    if (method !== "GET") {
      const state = await this.ctx.storageState();
      const csrf = state.cookies.find((c) => c.name === "sw_csrf")?.value;
      if (csrf) headers["X-CSRF-Token"] = csrf;
    }
    if (options.contentType) headers["Content-Type"] = options.contentType;
    return this.ctx.fetch(`/api/v1${path}`, {
      method,
      headers,
      data: options.body ?? options.data,
    });
  }

  /** Like {@link raw}, but fails unless the answer is 2xx, and parses JSON. */
  async json<T>(
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options: { data?: unknown; body?: Buffer; contentType?: string } = {},
  ): Promise<T> {
    const res = await this.raw(method, path, options);
    await expectOk(res, `${method} ${path}`);
    return (await res.json()) as T;
  }
}

async function expectOk(res: APIResponse, what: string): Promise<void> {
  if (!res.ok()) {
    throw new Error(`${what}: HTTP ${String(res.status())} ${await res.text()}`);
  }
}

/** Polls a scan until it is done; fails when it fails or takes longer than `timeoutMs`. */
export async function waitForScan(api: Api, scanId: string, timeoutMs = 120_000): Promise<void> {
  const until = Date.now() + timeoutMs;
  for (;;) {
    const scan = await api.json<{ status: string; error: string | null }>(
      "GET",
      `/scans/${scanId}`,
    );
    if (scan.status === "done") return;
    if (scan.status === "failed") throw new Error(`scan ${scanId} failed: ${String(scan.error)}`);
    if (Date.now() > until) throw new Error(`scan ${scanId} still ${scan.status}`);
    await new Promise((r) => setTimeout(r, 1_000));
  }
}
