import { Blob as NodeBlob } from "node:buffer";
import { describe, expect, it } from "vitest";
import { createHttpAdminSource, createMockAdminSource } from "@/lib/api/admin-source";
import { createApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

function first<T>(list: readonly T[]): T {
  const item = list[0];
  if (item === undefined) throw new Error("empty list");
  return item;
}

const BASE = "http://stackweight.test";

function recorder(answer: (req: Request) => Response) {
  const seen: Request[] = [];
  return {
    seen,
    fetch: (req: Request) => {
      seen.push(req.clone());
      return Promise.resolve(answer(req));
    },
  };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("admin source over HTTP", () => {
  it("reads pricing status from GET /pricing/status", async () => {
    const r = recorder(() => json([{ provider: "aws", active: null, latest: null }]));
    const src = createHttpAdminSource(() =>
      createApiClient({ baseUrl: BASE, fetch: r.fetch, cookies: () => "sw_csrf=t" }),
    );
    expect(await src.pricingStatus()).toEqual([{ provider: "aws", active: null, latest: null }]);
    expect(new URL(first(r.seen).url).pathname).toBe("/api/v1/pricing/status");
  });

  it("refresh posts the providers and force flag with the CSRF header", async () => {
    const r = recorder(() => json({ job_ids: ["j1", "j2"] }, 202));
    const src = createHttpAdminSource(() =>
      createApiClient({ baseUrl: BASE, fetch: r.fetch, cookies: () => "sw_csrf=t" }),
    );
    expect(await src.refreshPricing(["aws", "gcp"], true)).toEqual({ job_ids: ["j1", "j2"] });
    const req = first(r.seen);
    expect(req.method).toBe("POST");
    expect(new URL(req.url).pathname).toBe("/api/v1/pricing/refresh");
    expect(req.headers.get("X-CSRF-Token")).toBe("t");
    expect(await req.json()).toEqual({ providers: ["aws", "gcp"], force: true });
  });

  it("import sends the file as gzip with force in the query", async () => {
    const r = recorder(() => json({ job_ids: ["j3"] }, 202));
    const src = createHttpAdminSource(() =>
      createApiClient({ baseUrl: BASE, fetch: r.fetch, cookies: () => "sw_csrf=t" }),
    );
    // A Node Blob: jsdom's Blob cannot be read by the fetch Request in tests.
    const file = new NodeBlob([new Uint8Array([0x1f, 0x8b, 8, 0])], {
      type: "application/gzip",
    }) as unknown as Blob;
    await src.importPricing(file, false);
    const req = first(r.seen);
    const url = new URL(req.url);
    expect(url.pathname).toBe("/api/v1/pricing/import");
    expect(url.searchParams.get("force")).toBe("false");
    expect(req.headers.get("Content-Type")).toBe("application/gzip");
    expect(new Uint8Array(await req.arrayBuffer())).toEqual(new Uint8Array([0x1f, 0x8b, 8, 0]));
  });

  it("turns a 403 into an ApiError with the server's sentence", async () => {
    const r = recorder(
      () =>
        new Response(
          JSON.stringify({
            title: "Forbidden",
            status: 403,
            detail: "Only a superadmin can do this.",
          }),
          {
            status: 403,
            headers: { "Content-Type": "application/problem+json" },
          },
        ),
    );
    const src = createHttpAdminSource(() => createApiClient({ baseUrl: BASE, fetch: r.fetch }));
    await expect(src.refreshPricing(["aws"], false)).rejects.toThrow(ApiError);
    await expect(src.refreshPricing(["aws"], false)).rejects.toThrow(/Only a superadmin/);
  });

  it("reads users from GET /admin/users", async () => {
    const r = recorder(() => json([]));
    const src = createHttpAdminSource(() => createApiClient({ baseUrl: BASE, fetch: r.fetch }));
    expect(await src.users()).toEqual([]);
    expect(new URL(first(r.seen).url).pathname).toBe("/api/v1/admin/users");
  });

  it("updates a user with PATCH /admin/users/{id} and the CSRF header", async () => {
    const r = recorder(() => json({ id: "u1", disabled: true }));
    const src = createHttpAdminSource(() =>
      createApiClient({ baseUrl: BASE, fetch: r.fetch, cookies: () => "sw_csrf=t" }),
    );
    await src.updateUser("u1", { disabled: true });
    const req = first(r.seen);
    expect(req.method).toBe("PATCH");
    expect(new URL(req.url).pathname).toBe("/api/v1/admin/users/u1");
    expect(req.headers.get("X-CSRF-Token")).toBe("t");
    expect(await req.json()).toEqual({ disabled: true });
  });

  it("reads organisations from GET /admin/orgs", async () => {
    const r = recorder(() => json([]));
    const src = createHttpAdminSource(() => createApiClient({ baseUrl: BASE, fetch: r.fetch }));
    expect(await src.orgs()).toEqual([]);
    expect(new URL(first(r.seen).url).pathname).toBe("/api/v1/admin/orgs");
  });
});

describe("mock admin source", () => {
  it("refresh marks the chosen providers as building", async () => {
    const src = createMockAdminSource();
    const q = await src.refreshPricing(["azure"], false);
    expect(q.job_ids).toHaveLength(1);
    const status = await src.pricingStatus();
    expect(status.find((s) => s.provider === "azure")?.latest?.status).toBe("building");
    expect(status.find((s) => s.provider === "aws")?.latest?.status).toBe("active");
  });

  it("refuses to demote or disable the last enabled superadmin", async () => {
    const src = createMockAdminSource();
    await expect(src.updateUser("usr_cj", { is_superadmin: false })).rejects.toThrow(
      /at least one enabled superadmin/,
    );
    await expect(src.updateUser("usr_cj", { disabled: true })).rejects.toThrow(/your own/);
    const made = await src.updateUser("usr_mira", { is_superadmin: true });
    expect(made.is_superadmin).toBe(true);
    const demoted = await src.updateUser("usr_cj", { is_superadmin: false });
    expect(demoted.is_superadmin).toBe(false);
  });

  it("refuses a refresh with no providers", async () => {
    await expect(createMockAdminSource().refreshPricing([], false)).rejects.toThrow(/at least one/);
  });
});
