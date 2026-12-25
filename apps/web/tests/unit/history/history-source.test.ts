import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { createHttpHistory, readMoney } from "@/lib/api/history-source";
import { createJsonClient } from "@/lib/api/json-client";
import type { LoadVersion, Schema } from "@/lib/api/types";

interface Call {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
  headers: Headers;
}

/** An HTTP source over a pretend server that answers every call with the same thing. */
function serving(answer: unknown, status = 200) {
  const calls: Call[] = [];
  const client = createJsonClient({
    baseUrl: "http://web.test",
    cookies: () => "sw_csrf=token-1",
    fetch: async (r) => {
      const url = new URL(r.url);
      const text = await r.text();
      calls.push({
        method: r.method,
        path: url.pathname.replace("/api/v1", ""),
        query: url.searchParams,
        body: text ? (JSON.parse(text) as unknown) : null,
        headers: r.headers,
      });
      return status === 204
        ? new Response(null, { status })
        : new Response(JSON.stringify(answer), {
            status,
            headers: { "content-type": "application/json" },
          });
    },
  });
  return { source: createHttpHistory(client), calls };
}

const side = (total: string) => ({
  total_usd: total,
  coverage: 0.94,
  resources: 33,
  unpriced: ["aws_ses_domain.mail"],
  frameworks: ["terraform"],
});

const change = {
  before: side("897.00"),
  after: side("1203.40"),
  delta_usd: "306.40",
  same_inputs: false,
  steps: [
    {
      id: "a",
      kind: "add",
      address: "aws_nat_gateway.b",
      label: "nat-b",
      title: "nat-b added",
      why: "",
      usd: "306.40",
    },
    {
      id: "b",
      kind: "change",
      address: "x.y",
      label: "mail",
      title: "mail",
      why: "",
      usd: null,
      count: 3,
    },
  ],
  match: { matched: 30, renamed: 1, only_before: 0, only_after: 2 },
  summary: "",
} as unknown as Schema<"Change">;

describe("reading the server's answers", () => {
  it("turns money into numbers however deep, and keeps a missing price missing", () => {
    expect(
      readMoney({ usd: "1.50", rows: [{ delta_usd: null, before_usd: "0.10", name: "12.5" }] }),
    ).toEqual({ usd: 1.5, rows: [{ delta_usd: null, before_usd: 0.1, name: "12.5" }] });
  });

  it("fills in what a comparison leaves out", async () => {
    const { source, calls } = serving(change);
    const answer = await source.change("p1", "14", "try/cdk", true);
    if (answer.state !== "done") throw new Error("still pending");
    expect(answer.change.after.total_usd).toBe(1203.4);
    expect(answer.change.steps.map((s) => [s.usd, s.count, s.caused_by])).toEqual([
      [306.4, 1, null],
      [null, 3, null],
    ]);
    expect(answer.change.scenes).toEqual([]);
    expect(Object.fromEntries(calls[0]?.query ?? [])).toEqual({
      from: "14",
      to: "try/cdk",
      same_inputs: "true",
    });
  });

  it("knows a comparison that is still being worked out", async () => {
    const { source } = serving({ job: "j1", progress: 0.4 }, 202);
    expect(await source.change("p1", "14", "21", false)).toEqual({
      state: "pending",
      job: "j1",
      progress: 0.4,
    });
  });

  it("marks what a diagram gained and lost, and gives its links names", async () => {
    const node = (address: string, status: string) => ({
      address,
      type: "aws_instance",
      name: address,
      provider: "aws",
      attributes: {},
      region: "ap-south-1",
      status,
      before_usd: status === "added" ? null : "10.00",
      after_usd: status === "removed" ? null : "12.00",
    });
    const { source } = serving({
      resources: [node("a.x", "changed"), node("a.y", "added")],
      edges: [{ source: "a.x", target: "a.y", kind: "network", status: "added" }],
      groups: [],
      security_group_hulls: {},
    });
    const d = await source.diagram("p1", "1", "2");
    expect(d.changes["a.y"]).toMatchObject({ status: "added", before_usd: null, after_usd: 12 });
    expect(Object.values(d.edge_changes)).toEqual(["added"]);
    expect(d.edges.map((e) => e.id)).toEqual(Object.keys(d.edge_changes));
  });

  it("reads deployments, and keeps an unknown price for data between clouds", async () => {
    const { source } = serving({
      scan_id: "s1",
      number: 21,
      read_at: null,
      version: 4,
      settings: {},
      deployments: [],
      overlaps: [],
      crossings: [{ source: "aws", target: "gcp", gb_per_month: 5, adds_ms: 3, usd: null }],
      total_usd: "1203.40",
    });
    const s = await source.deployments("p1");
    expect(s.total_usd).toBe(1203.4);
    expect(s.settings.owners).toEqual({});
    expect(s.crossings[0]).toMatchObject({ usd: null, delay_ms: 3, gb_month: 5 });
  });
});

describe("writing", () => {
  it("sends the settings with the version they were read with, and the CSRF token", async () => {
    const { source, calls } = serving({
      number: null,
      scan_id: null,
      read_at: null,
      version: 5,
      settings: {},
      deployments: [],
      overlaps: [],
      crossings: [],
      total_usd: null,
    });
    const settings = {
      roles: { staging: "copy" as const },
      copy_of: {},
      order: [],
      clusters: {},
      owners: {},
      names: {},
    };
    await source.saveDeployments("p1", settings, 4);
    expect(calls[0]?.headers.get("if-match")).toBe('"4"');
    expect(calls[0]?.headers.get("x-csrf-token")).toBe("token-1");
    expect(calls[0]?.body).toEqual(settings);
  });

  it("names merge conflicts by the key a choice needs", async () => {
    const { source, calls } = serving({
      conflicts: [{ key: "load", detail: "d", ours: "o", theirs: "t" }],
      change: null,
      scan: null,
    });
    const r = await source.merge("p1", {
      from: "cdk",
      into: "main",
      message: "m",
      choices: { load: "theirs" },
      dryRun: true,
    });
    expect(r.conflicts[0]).toMatchObject({ what: "load", ours: "o", theirs: "t" });
    expect(calls[0]?.body).toMatchObject({ choices: { load: "theirs" }, dry_run: true });
  });

  it("repeats `set` for every slider of the flow", async () => {
    const { source, calls } = serving({
      actions: [],
      action: "a",
      title: "A",
      scale: 2,
      per_s: 1,
      inputs: [],
      hops: [],
      total_usd: null,
      calls_per_s: 1,
      over: [],
      notes: [],
    });
    await source.flow("s1", "a", { scale: 2, inputs: { photos: 3, sizes: 2 } });
    expect(calls[0]?.query.getAll("set")).toEqual(["photos=3", "sizes=2"]);
  });

  it("gives the server's own words when it says no", async () => {
    const { source } = serving(
      {
        type: "about:blank",
        title: "Conflict",
        status: 409,
        detail: "cdk has 2 scans that no other branch has.",
        code: "not_merged",
      },
      409,
    );
    await expect(source.deleteBranch("b1")).rejects.toMatchObject({
      status: 409,
      message: expect.stringContaining("2 scans") as string,
    });
  });
});

describe("the server has every endpoint the history calls", () => {
  const api = JSON.parse(readFileSync("lib/api/openapi.json", "utf8")) as {
    paths: Record<string, Record<string, { parameters?: { name: string; in: string }[] }>>;
  };
  const settings = { roles: {}, copy_of: {}, order: [], clusters: {}, owners: {}, names: {} };
  const version = { set: "d1", version: 2 } as LoadVersion;
  type Source = ReturnType<typeof serving>["source"];
  const every: [string, (s: Source) => Promise<unknown>][] = [
    ["history", (s) => s.history("p1", { branch: "main", cursor: "c" })],
    ["chart", (s) => s.chart("p1", "load")],
    ["change", (s) => s.change("p1", "1", "2", true)],
    ["code", (s) => s.code("p1", "1", "2")],
    ["diagram", (s) => s.diagram("p1", "1", "2")],
    ["resource", (s) => s.resource("p1", "a.b", "main")],
    ["branches", (s) => s.branches("p1")],
    ["createBranch", (s) => s.createBranch("p1", "b", "14")],
    ["updateBranch", (s) => s.updateBranch("b1", { state: "closed" })],
    ["deleteBranch", (s) => s.deleteBranch("b1", true)],
    ["merge", (s) => s.merge("p1", { from: "a", into: "b", message: "" })],
    ["tag", (s) => s.tag("p1", "release/1", "14")],
    ["untag", (s) => s.untag("p1", "live")],
    ["restore", (s) => s.restore("p1", "14", "main")],
    ["deployments", (s) => s.deployments("p1")],
    ["saveDeployments", (s) => s.saveDeployments("p1", settings, 1)],
    ["flow", (s) => s.flow("s1", "a", { scale: 1, inputs: { x: 1 } })],
    ["loadVersions", (s) => s.loadVersions("p1")],
    ["loadChange", (s) => s.loadChange("p1", 1, 2)],
    ["restoreLoad", (s) => s.restoreLoad(version)],
    ["device", (s) => s.device("BCDF-2345")],
    ["answerDevice", (s) => s.answerDevice({ code: "BCDF-2345", approve: true })],
    ["terminals", (s) => s.terminals()],
    ["disconnect", (s) => s.disconnect("k1")],
  ];

  it.each(every)("%s", async (_name, run) => {
    const { source, calls } = serving({});
    // The answer is empty, so reading it can fail; what matters here is the call.
    await run(source).catch(() => undefined);
    expect(calls.length).toBeGreaterThan(0);
    for (const c of calls) {
      const found = Object.entries(api.paths).find(([path, methods]) => {
        const pattern = path.replace(/^\/api\/v1/, "").replace(/\{[^}]+\}/g, "[^/]+");
        return c.method.toLowerCase() in methods && new RegExp(`^${pattern}$`).test(c.path);
      });
      expect(found, `${c.method} ${c.path}`).toBeDefined();
      const known = found?.[1][c.method.toLowerCase()]?.parameters ?? [];
      for (const name of c.query.keys())
        expect(
          known.some((p) => p.in === "query" && p.name === name),
          `${c.path}?${name}`,
        ).toBe(true);
    }
  });
});
