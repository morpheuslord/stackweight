// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  createHttpBenchmarkSource,
  importForm,
  toBenchmarkEntry,
} from "@/lib/api/benchmarks-source";
import { createApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { Schema } from "@/lib/api/types";
import { fakeServer } from "./fake-server";

type Routes = Parameters<typeof fakeServer>[0];

function source(routes: Routes) {
  const server = fakeServer(routes);
  const client = createApiClient({
    baseUrl: "http://stackweight.test",
    fetch: server.fetch,
    cookies: () => "sw_csrf=tok",
  });
  return { api: createHttpBenchmarkSource(() => client), requests: server.requests };
}

const LIBRARY: Schema<"BenchmarkEntry"> = {
  id: "aws-rds-r6g-large-write",
  match: { provider: "aws", type: "aws_db_instance", instance_class: "db.r6g.large", tags: [] },
  dimension: "db_write_per_s",
  capacity: 7500,
  unit: "ops/s",
  scope: "per_instance",
  method: "measured_public",
  source: {
    title: "Published pgbench run",
    url: "https://example.com/run",
    retrieved: "2026-11-02",
  },
  conditions: "pgbench TPC-B, 64 clients",
};

const MEASURED: Schema<"BenchmarkEntry"> = {
  ...LIBRARY,
  id: "prj-pgbench-1",
  method: "user_measured",
  capacity: 9100,
  source: { title: "pgbench run", retrieved: "2026-12-19" },
};

const PGBENCH =
  "transaction type: <builtin: TPC-B (sort of)>\ntps = 910.5 (without initial connection time)\n";

describe("benchmarks over HTTP", () => {
  it("maps library entries and drops match values that are not plain", () => {
    const entry = toBenchmarkEntry(LIBRARY, "library");
    expect(entry).toMatchObject({
      match: { provider: "aws", type: "aws_db_instance", instance_class: "db.r6g.large" },
      capacity: 7500,
      formula: null,
      notes: null,
      scope_kind: "library",
      source: { url: "https://example.com/run" },
    });
    expect(entry.match).not.toHaveProperty("tags");
  });

  it("reads the library and this project's own entries", async () => {
    const { api } = source({
      "GET /api/v1/benchmarks": { body: [LIBRARY] },
      "GET /api/v1/projects/prj-1/benchmarks": {
        body: [
          { scope: "project", shadowed: false, entry: MEASURED },
          { scope: "library", shadowed: true, entry: LIBRARY },
        ],
      },
    });
    expect((await api.library()).map((e) => e.id)).toEqual(["aws-rds-r6g-large-write"]);
    const own = await api.projectEntries("prj-1");
    expect(own).toHaveLength(1);
    expect(own[0]).toMatchObject({
      id: "prj-pgbench-1",
      scope_kind: "project",
      source: { url: null },
    });
  });

  it("previews in the browser without calling the server", async () => {
    const { api, requests } = source({});
    const input = {
      tool: "pgbench" as const,
      output: PGBENCH,
      match: { provider: "aws", type: "aws_db_instance" },
      retrieved: "2026-12-19",
    };
    const entries = await api.previewImport("prj-1", input);
    expect(entries.length).toBeGreaterThan(0);
    expect(requests).toHaveLength(0);
    await expect(api.previewImport("prj-1", { ...input, output: " " })).rejects.toBeInstanceOf(
      ApiError,
    );
  });

  it("imports a run as a multipart form and returns the server's entries", async () => {
    const { api, requests } = source({
      "POST /api/v1/projects/prj-1/benchmarks/import": {
        status: 201,
        body: { tool: "pgbench", entries: [MEASURED] },
      },
    });
    const saved = await api.saveImport("prj-1", {
      tool: "pgbench",
      output: PGBENCH,
      match: { provider: "aws", type: "aws_db_instance" },
      retrieved: "2026-12-19",
    });
    expect(saved.map((e) => e.id)).toEqual(["prj-pgbench-1"]);
    const sent = requests[0];
    expect(sent?.headers.get("content-type")).toMatch(/^multipart\/form-data/);
    expect(sent?.headers.get("X-CSRF-Token")).toBe("tok");
    expect(String(sent?.body)).toContain('{"provider":"aws","type":"aws_db_instance"}');
  });

  it("builds the form fields the server reads", async () => {
    const form = importForm({
      tool: "k6",
      output: "{}",
      match: { provider: "aws", type: "aws_lb" },
      retrieved: "",
    });
    expect(form.get("tool")).toBe("k6");
    expect(form.get("retrieved")).toBeNull();
    expect(await (form.get("file") as Blob).text()).toBe("{}");
  });

  it("removes one imported entry", async () => {
    const { api, requests } = source({
      "DELETE /api/v1/projects/prj-1/benchmarks/prj-pgbench-1": { status: 204 },
    });
    await api.removeProjectEntry("prj-1", "prj-pgbench-1");
    expect(requests[0]?.method).toBe("DELETE");
  });
});
