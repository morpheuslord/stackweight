import { describe, expect, it, vi } from "vitest";
import { toScenario } from "@/lib/api/adapters";
import { createApiClient } from "@/lib/api/client";
import { ApiError, ScenarioConflictError } from "@/lib/api/errors";
import {
  applyScanEvent,
  createWorkspaceSource,
  placeQuery,
  PROGRESS_STREAM_DELAY_MS,
  progressToken,
  type UploadTransport,
} from "@/lib/api/http-workspace";
import type { Sweep, UploadProgress } from "@/lib/api/types";
import type { CalcProgress } from "@/lib/progress";
import { fakeServer } from "./fake-server";
import { evaluationOut, GRAPH, scanOut, scenarioOut, UNKNOWNS } from "./server-fixtures";

type Routes = Parameters<typeof fakeServer>[0];
const BASE = "http://stackweight.test";

function sseResponse(stages: string[]): Response {
  const body = stages
    .map(
      (stage) =>
        `event: ${stage}\ndata: ${JSON.stringify({ stage, message: stage === "failed" ? "No Terraform or Ansible files found" : stage, progress: null, at: "2026-12-20T10:00:00Z" })}\n\n`,
    )
    .join("");
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}

function source(routes: Routes, extra: { upload?: UploadTransport; stream?: Response } = {}) {
  const server = fakeServer(routes);
  const client = createApiClient({
    baseUrl: BASE,
    fetch: server.fetch,
    cookies: () => "sw_csrf=tok",
  });
  const raw = vi.fn((request: Request) => {
    const path = new URL(request.url).pathname;
    if (path.endsWith("/events") && extra.stream) return Promise.resolve(extra.stream);
    return server.fetch(request);
  });
  const api = createWorkspaceSource(client, {
    baseUrl: BASE,
    fetch: raw,
    cookies: () => "sw_csrf=tok",
    ...(extra.upload ? { upload: extra.upload } : {}),
  });
  return { api, requests: server.requests, raw };
}

const SCENARIOS = "GET /api/v1/scans/scan-1/scenarios";

describe("scans and the diagram", () => {
  it("lists scans newest first with numbers", async () => {
    const { api } = source({
      "GET /api/v1/projects/prj-1/scans": {
        body: [
          scanOut("s1", "2026-12-01T00:00:00Z"),
          scanOut("s2", "2026-12-02T00:00:00Z", "done", 3),
        ],
      },
    });
    const scans = await api.scans("prj-1");
    expect(scans.map((s) => s.number)).toEqual([3, 1]);
  });

  it("renames, deletes, lists files and saves a revision", async () => {
    const renamed = { ...scanOut("s1", "2026-12-01T00:00:00Z"), name: "Nightly" };
    const child = {
      ...scanOut("s2", "2026-12-02T00:00:00Z", "queued", 2),
      parent_scan_id: "s1",
    };
    const { api, requests } = source({
      "PATCH /api/v1/scans/s1": { body: renamed },
      "DELETE /api/v1/scans/s1": { status: 204 },
      "GET /api/v1/scans/s1/files": {
        body: {
          scan_id: "s1",
          available: true,
          unavailable_reason: null,
          keeps_uploads: true,
          editable_limit_bytes: 1048576,
          files: [{ path: "main.tf", size: 12, editable: true }],
        },
      },
      "GET /api/v1/scans/s1/files/content": { body: { path: "main.tf", content: "x = 1\n" } },
      "POST /api/v1/scans/s1/revisions": { status: 202, body: child },
    });
    expect((await api.renameScan("s1", "  Nightly ")).label).toBe("Nightly");
    const files = await api.scanFiles("s1");
    expect(files).toMatchObject({ available: true, reason: null, editable_limit: 1048576 });
    expect(await api.scanFile("s1", "main.tf")).toBe("x = 1\n");
    const made = await api.reviseScan("s1", {
      changes: [{ path: "main.tf", content: "x = 2\n" }],
      deleted: [],
      name: " ",
    });
    expect(made).toMatchObject({ number: 2, parent_id: "s1", label: "Scan #2" });
    await api.deleteScan("s1");
    const writes = requests.filter((r) => r.method !== "GET").map((r) => [r.method, r.body]);
    expect(writes).toEqual([
      ["PATCH", { name: "Nightly" }],
      ["POST", { changes: [{ path: "main.tf", content: "x = 2\n" }], deleted: [], name: null }],
      ["DELETE", undefined],
    ]);
    const read = requests.find((r) => r.path.endsWith("/files/content"));
    expect(read?.search).toBe("?path=main.tf");
  });

  it("reads the graph and unknowns through the adapters", async () => {
    const { api } = source({
      "GET /api/v1/scans/scan-1/graph": { body: GRAPH },
      "GET /api/v1/scans/scan-1/unknowns": { body: UNKNOWNS },
    });
    const graph = await api.graph("scan-1");
    expect(graph.scan_id).toBe("scan-1");
    expect(graph.resources).toHaveLength(3);
    expect((await api.unknowns("scan-1")).items).toHaveLength(3);
  });
});

describe("uploads", () => {
  const file = new File([new Uint8Array(1000)], "stack.zip", { type: "application/zip" });

  it("reports bytes, then the scan's stages from the event stream", async () => {
    const transport = vi.fn<UploadTransport>((_url, _file, _headers, onBytes) => {
      onBytes(400);
      onBytes(1000);
      return Promise.resolve({
        status: 202,
        body: scanOut("s9", "2026-12-20T10:00:00Z", "queued", 2),
      });
    });
    const { api, raw } = source(
      { "GET /api/v1/projects/prj-1/scans": { body: [scanOut("s1", "2026-12-01T00:00:00Z")] } },
      {
        upload: transport,
        stream: sseResponse([
          "queued",
          "extracting",
          "parsing",
          "building_graph",
          "evaluating",
          "done",
        ]),
      },
    );
    const seen: UploadProgress[] = [];
    const final = await api.upload("prj-1", file, (p) => seen.push(structuredClone(p)));

    const [url, , headers] = transport.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/api/v1/projects/prj-1/scans/upload`);
    expect(headers).toMatchObject({ "Content-Type": "application/zip", "X-CSRF-Token": "tok" });
    expect(seen.map((p) => p.uploaded_bytes).slice(0, 3)).toEqual([0, 400, 1000]);
    expect(final.scan_number).toBe(2);
    expect(final.scan_id).toBe("s9");
    expect(final.stages.every((s) => s.state === "done")).toBe(true);
    const parsing = seen.find((p) => p.stages[2]?.state === "active");
    expect(parsing?.stages.map((s) => s.state)).toEqual([
      "done",
      "done",
      "active",
      "waiting",
      "waiting",
    ]);
    expect(new URL(raw.mock.calls.at(-1)?.[0].url ?? "").pathname).toBe("/api/v1/scans/s9/events");
  });

  it("asks for a zip's environments, and names the one that was picked", async () => {
    const found = [{ name: "prod", files: ["prod.tfvars"] }];
    const transport = vi.fn<UploadTransport>(() => Promise.resolve({ status: 200, body: found }));
    const { api } = source({}, { upload: transport });
    expect(await api.uploadEnvironments("prj-1", file)).toEqual(found);
    const [url, sent, headers] = transport.mock.calls[0] ?? [];
    expect(url).toBe(`${BASE}/api/v1/projects/prj-1/scans/environments`);
    expect(sent).toBe(file);
    expect(headers).toMatchObject({ "Content-Type": "application/zip", "X-CSRF-Token": "tok" });
    expect(placeQuery({ environment: "prod" })).toBe("?environment=prod");
    expect(placeQuery({ environment: "" })).toBe("");
  });

  it("throws the server's problem when the upload is refused", async () => {
    const transport: UploadTransport = () =>
      Promise.resolve({
        status: 413,
        body: { title: "Content Too Large", status: 413, detail: "The archive is over the limit." },
      });
    const { api } = source(
      { "GET /api/v1/projects/prj-1/scans": { body: [] } },
      { upload: transport },
    );
    await expect(api.upload("prj-1", file, () => undefined)).rejects.toThrow(
      "The archive is over the limit.",
    );
  });

  it("throws the stage message when the scan fails", async () => {
    const transport: UploadTransport = () =>
      Promise.resolve({ status: 202, body: scanOut("s9", "2026-12-20T10:00:00Z", "queued") });
    const { api } = source(
      { "GET /api/v1/projects/prj-1/scans": { body: [] } },
      { upload: transport, stream: sseResponse(["queued", "parsing", "failed"]) },
    );
    await expect(api.upload("prj-1", file, () => undefined)).rejects.toThrow(
      "No Terraform or Ansible files found",
    );
  });

  it("leaves progress alone for stages it does not know", () => {
    const p: UploadProgress = {
      file_name: "a.zip",
      size_bytes: 1,
      uploaded_bytes: 1,
      scan_number: 1,
      started_at: "now",
      stages: [],
    };
    expect(
      applyScanEvent(p, {
        stage: "mystery" as never,
        message: "",
        progress: null,
        step: null,
        done: null,
        total: null,
        eta_seconds: null,
        at: "",
      }),
    ).toBe(p);
  });
});

describe("scenarios", () => {
  it("creates a scenario with the edited content as its spec", async () => {
    const { api, requests } = source({
      "POST /api/v1/scans/scan-1/scenarios": { status: 201, body: scenarioOut("scn-new", 1) },
    });
    const base = toScenario(scenarioOut("scn-base", 1));
    const created = await api.createScenario("scan-1", "Copy of Baseline", base);
    expect(created.id).toBe("scn-new");
    expect(requests[0]?.body).toMatchObject({
      name: "Copy of Baseline",
      spec: { variable_fills: { db_class: "db.m6g.large" }, load_inputs: { peak_factor: 2 } },
    });
  });

  it("saves with If-Match set to the scenario's version", async () => {
    const { api, requests } = source({
      "PATCH /api/v1/scenarios/scn-r6g": { body: scenarioOut("scn-r6g", 5) },
    });
    const scenario = toScenario(scenarioOut("scn-r6g", 4));
    const saved = await api.saveScenario(scenario, { ...scenario, name: "Renamed" });
    expect(requests[0]?.headers.get("if-match")).toBe('"4"');
    expect(requests[0]?.headers.get("x-csrf-token")).toBe("tok");
    expect(requests[0]?.body).toMatchObject({ name: "Renamed" });
    expect(saved.version).toBe("5");
  });

  it("turns a 409 into a conflict that carries the server's copy", async () => {
    const theirs = scenarioOut("scn-r6g", 6, {
      "aws_db_instance.main": { instance_class: "db.r6g.xlarge" },
    });
    const { api } = source({
      "PATCH /api/v1/scenarios/scn-r6g": {
        status: 409,
        body: {
          type: "about:blank",
          title: "Conflict",
          status: 409,
          code: "version_conflict",
          detail: "The scenario changed after you read it.",
          current: theirs,
        },
      },
    });
    const scenario = toScenario(scenarioOut("scn-r6g", 4));
    const error = await api.saveScenario(scenario, scenario).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ScenarioConflictError);
    const conflict = error as ScenarioConflictError;
    expect(conflict.status).toBe(409);
    expect(conflict.current.version).toBe("6");
    expect(conflict.current.overrides).toEqual(theirs.spec.overrides);
  });

  it("keeps a 409 without a scenario, and a 428, as plain API errors", async () => {
    const { api } = source({
      "PATCH /api/v1/scenarios/a": { status: 409, body: { title: "Conflict", status: 409 } },
      "PATCH /api/v1/scenarios/b": {
        status: 428,
        body: { title: "Precondition Required", status: 428, detail: "Send If-Match." },
      },
    });
    const a = toScenario({ ...scenarioOut("a", 1) });
    const b = toScenario({ ...scenarioOut("b", 1) });
    const first = await api.saveScenario(a, a).catch((e: unknown) => e);
    expect(first).toBeInstanceOf(ApiError);
    expect(first).not.toBeInstanceOf(ScenarioConflictError);
    await expect(api.saveScenario(b, b)).rejects.toThrow("Send If-Match.");
  });

  it("deletes a scenario", async () => {
    const { api, requests } = source({ "DELETE /api/v1/scenarios/scn-r6g": { status: 204 } });
    await api.deleteScenario("scn-r6g");
    expect(requests[0]?.method).toBe("DELETE");
  });
});

describe("evaluation, compare and export", () => {
  it("evaluates inline and maps the estimate", async () => {
    const { api, requests } = source({
      "POST /api/v1/scans/scan-1/evaluate": { body: evaluationOut("120", "73") },
    });
    const scenario = toScenario(scenarioOut("scn-base", 1));
    const evaluation = await api.evaluate("scan-1", scenario.id, scenario);
    expect(evaluation.estimate.total_monthly).toBe(120);
    expect(evaluation.scenario_id).toBe("scn-base");
    expect(requests[0]?.body).toMatchObject({
      load_inputs: { driver_values: { users: 1000 }, scale: 1 },
    });
  });

  it("asks for a class suggestion with the edited scenario and maps it", async () => {
    const { api, requests } = source({
      "POST /api/v1/scans/scan-1/class-suggestion": {
        body: {
          address: "aws_db_instance.main",
          attribute: "instance_class",
          current_class: "db.t3.medium",
          target: 0.7,
          current_monthly_usd: null,
          suggested: {
            instance_class: "db.r6g.large",
            capacity: 6200,
            util_peak: 0.5,
            band: "low",
            meets_target: true,
            monthly_usd: "216.08",
            delta_usd: null,
          },
          options: [],
          reason: null,
        },
      },
    });
    const scenario = toScenario(scenarioOut("scn-base", 1));
    const s = await api.suggestClass("scan-1", scenario, "aws_db_instance.main");
    expect(requests[0]?.body).toMatchObject({
      address: "aws_db_instance.main",
      scenario: { load_inputs: { driver_values: { users: 1000 } } },
    });
    expect(s.suggested).toMatchObject({ instance_class: "db.r6g.large", monthly: 216.08 });
    expect(s.suggested?.delta).toBeNull();
    expect(s.current_monthly).toBeNull();
  });

  it("asks the server to compare saved scenarios", async () => {
    const { api, requests } = source({
      [SCENARIOS]: { body: [scenarioOut("scn-base", 1), scenarioOut("scn-r6g", 2)] },
      "GET /api/v1/scenarios/scn-base/compare": {
        body: {
          base_scenario_id: "scn-base",
          other_scenario_id: "scn-r6g",
          total: { key: "total", base_usd: "100", other_usd: "130", delta_usd: "30" },
          by_category: [],
          by_resource: [],
          state_changes: {},
        },
      },
    });
    const [base, other] = await api.scenarios("scan-1");
    if (!base || !other) throw new Error("fixtures");
    const c = await api.compare("scan-1", base, other);
    expect(c.other.total_monthly).toBe(130);
    expect(requests.at(-1)?.search).toBe("?with=scn-r6g");
  });

  it("evaluates both sides when the open scenario has unsaved edits", async () => {
    let call = 0;
    const { api, requests } = source({
      [SCENARIOS]: { body: [scenarioOut("scn-base", 1), scenarioOut("scn-r6g", 2)] },
      "POST /api/v1/scans/scan-1/evaluate": () => {
        call += 1;
        return { body: call === 1 ? evaluationOut("100", "70") : evaluationOut("140", "110") };
      },
    });
    const [base, other] = await api.scenarios("scan-1");
    if (!base || !other) throw new Error("fixtures");
    const edited = { ...other, toggles: { "aws_instance.api[0]": false } };
    const c = await api.compare("scan-1", base, edited);
    expect(requests.filter((r) => r.path.endsWith("/compare"))).toHaveLength(0);
    expect(c.resources[0]).toMatchObject({ address: "aws_db_instance.main", cost_delta: 40 });
  });

  it("downloads an export and reports a refusal", async () => {
    const { api, raw } = source({});
    raw.mockImplementationOnce(() =>
      Promise.resolve(
        new Response("address,type\n", { status: 200, headers: { "content-type": "text/csv" } }),
      ),
    );
    const blob = await api.exportScenario("scn-base", "csv");
    expect(await blob.text()).toBe("address,type\n");
    expect(raw.mock.calls[0]?.[0].url).toBe(`${BASE}/api/v1/scenarios/scn-base/export?format=csv`);
    await expect(api.exportScenario("missing", "json")).rejects.toBeInstanceOf(ApiError);
  });
});

describe("evaluation progress", () => {
  const event = (data: Record<string, unknown>) =>
    `event: ${String(data.stage)}\ndata: ${JSON.stringify({ at: "2026-12-23T10:00:00Z", ...data })}\n\n`;

  function slowSource(stream: string, answerAfterMs: number) {
    const server = fakeServer({
      "POST /api/v1/scans/scan-1/evaluate": { body: evaluationOut("120", "73") },
    });
    const slow = async (request: Request) => {
      await new Promise((r) => setTimeout(r, answerAfterMs));
      return server.fetch(request);
    };
    const client = createApiClient({ baseUrl: BASE, fetch: slow, cookies: () => "sw_csrf=tok" });
    let streamSignal: AbortSignal | null = null;
    const raw = vi.fn((request: Request) => {
      streamSignal = request.signal;
      return Promise.resolve(
        new Response(stream, { status: 200, headers: { "content-type": "text/event-stream" } }),
      );
    });
    const api = createWorkspaceSource(client, { baseUrl: BASE, fetch: raw });
    return { api, requests: server.requests, raw, signal: () => streamSignal };
  }

  it("asks for a sweep with a progress token and forwards the server's reports", async () => {
    const stream =
      event({ stage: "queued", message: "Waiting for an evaluation worker" }) +
      event({
        stage: "evaluating",
        message: "Load sweep: point 7 of 20",
        progress: 0.4,
        step: "sweep",
        done: 6,
        total: 20,
        eta_seconds: 12.3,
      }) +
      event({ stage: "done", message: "The estimate is ready.", progress: 1 });
    const { api, requests, raw } = slowSource(stream, PROGRESS_STREAM_DELAY_MS + 200);
    const scenario = toScenario(scenarioOut("scn-base", 1));
    const seen: CalcProgress[] = [];
    await api.evaluate("scan-1", scenario.id, scenario, {
      sweep: true,
      onProgress: (p) => seen.push(p),
    });
    const search = new URLSearchParams(requests[0]?.search ?? "");
    expect(search.get("sweep")).toBe("true");
    const token = search.get("progress") ?? "";
    expect(token).toMatch(/^[A-Za-z0-9_-]{24}$/);
    expect(raw).toHaveBeenCalledOnce();
    expect(raw.mock.calls[0]?.[0].url).toBe(`${BASE}/api/v1/evaluation-progress/${token}/events`);
    expect(seen.map((p) => p.step)).toEqual(["queued", "sweep"]);
    expect(seen[1]).toEqual({
      step: "sweep",
      message: "Load sweep: point 7 of 20",
      fraction: 0.4,
      done: 6,
      total: 20,
      eta_seconds: 12.3,
    });
  });

  it("hands the sweep's first points to the caller while the rest are computed", async () => {
    const coarse = {
      points: [
        {
          scale: 0.1,
          total_usd: "10.00",
          util_peak: { "aws_instance.api|cpu_ms_per_s": 0.05 },
          unpriced: 0,
        },
        {
          scale: 5,
          total_usd: null,
          util_peak: { "aws_instance.api|cpu_ms_per_s": 2.5 },
          unpriced: 2,
        },
      ],
    };
    const stream =
      event({
        stage: "evaluating",
        message: "Load sweep: first 2 points ready",
        step: "sweep",
        sweep: coarse,
      }) +
      event({
        stage: "evaluating",
        message: "Bad",
        step: "sweep",
        sweep: { points: [{ scale: "x" }] },
      }) +
      event({ stage: "done", message: "The estimate is ready.", progress: 1 });
    const { api } = slowSource(stream, PROGRESS_STREAM_DELAY_MS + 200);
    const scenario = toScenario(scenarioOut("scn-base", 1));
    const partials: Sweep[] = [];
    await api.evaluate("scan-1", scenario.id, scenario, {
      sweep: true,
      onProgress: () => undefined,
      onPartialSweep: (s) => partials.push(s),
    });
    expect(partials).toHaveLength(1); // the malformed one is ignored
    expect(partials[0]?.scales).toEqual([0.1, 5]);
    expect(partials[0]?.monthly_cost).toEqual([10, null]);
    expect(partials[0]?.unpriced).toEqual([0, 2]);
    expect(partials[0]?.series[0]?.utilisation).toEqual([0.05, 2.5]);
  });

  it("opens no stream for an evaluation that answers quickly", async () => {
    const { api, requests, raw } = slowSource("", 0);
    const scenario = toScenario(scenarioOut("scn-base", 1));
    await api.evaluate("scan-1", scenario.id, scenario, { onProgress: () => undefined });
    await new Promise((r) => setTimeout(r, PROGRESS_STREAM_DELAY_MS + 50));
    expect(new URLSearchParams(requests[0]?.search ?? "").has("sweep")).toBe(false);
    expect(raw).not.toHaveBeenCalled();
  });

  it("sends no token without a progress callback", async () => {
    const { api, requests } = slowSource("", 0);
    const scenario = toScenario(scenarioOut("scn-base", 1));
    await api.evaluate("scan-1", scenario.id, scenario);
    expect(requests[0]?.search).toBe("");
  });

  it("puts the baseline's step on the upload's evaluating stage", () => {
    const p: UploadProgress = {
      file_name: "stack.zip",
      size_bytes: 10,
      uploaded_bytes: 10,
      scan_number: 3,
      started_at: "",
      stages: [],
    };
    const next = applyScanEvent(p, {
      stage: "evaluating",
      message: "Pricing: 312 of 500 resources",
      progress: 0.2,
      step: "pricing",
      done: 312,
      total: 500,
      eta_seconds: null,
      at: "",
    });
    expect(next.calc?.message).toBe("Pricing: 312 of 500 resources");
    const done = applyScanEvent(next, { ...EMPTY_EVENT, stage: "done" });
    expect(done.calc).toBeNull();
  });

  it("makes random tokens", () => {
    expect(progressToken()).not.toBe(progressToken());
  });
});

const EMPTY_EVENT = {
  stage: "queued" as const,
  message: "",
  progress: null,
  step: null,
  done: null,
  total: null,
  eta_seconds: null,
  at: "",
};
