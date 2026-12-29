/**
 * Fixture-backed ApiSource for mock mode. Answers come from lib/mocks with a short delay so
 * loading and pending states are visible. Nothing here talks to a server.
 */
import { parseDocument } from "yaml";
import { mockAgentKeys, mockAudit, mockDirectory, mockGrants } from "../mocks/access";
import { mockDefinitionSet } from "../mocks/definitions";
import { compareMock, evaluateMock as evaluateListed } from "../mocks/engine";
import { withOwnPrices } from "../mocks/own-prices";
import { environmentsInZip, mockEnvironmentsOf } from "../mocks/environments";
import { playProgress } from "../mocks/progress";
import { mockGraph } from "../mocks/graph";
import { suggestMock } from "../mocks/suggest";
import { mockMe, mockProjects, mockScans, mockUpload } from "../mocks/projects";
import { mockScenarios } from "../mocks/scenarios";
import { latencyMock, timelineMock } from "../mocks/timeline";
import {
  SHOP_PROJECT_ID,
  SHOP_SCAN_ID,
  shopDefinitions,
  shopEvaluation,
  shopGraph,
  shopScenarios,
} from "../mocks/shop";
import {
  exampleDefinitions,
  exampleEvaluation,
  exampleGraph,
  scalingExample,
  scalingExampleOf,
} from "../mocks/scaling";
import {
  hasMockFile,
  MOCK_EDITABLE_LIMIT,
  mockFiles,
  mockFileText,
  storeMockRevision,
} from "../mocks/sources";
import { sourcePathProblem } from "../scan-files";
import { mockUnknowns } from "../mocks/unknowns";
import { addLoadVersion, recordUpload } from "../mocks/history/state";
import { lineDiff } from "../history/diff";
import { delay, LATENCY, mockAccountSource } from "./mock-account";
import { ApiError, ScenarioConflictError } from "./errors";
import type { ApiSource } from "./source";
import type {
  AgentKey,
  CreatedAgentKey,
  Diagnostic,
  Evaluation,
  Grant,
  Permission,
  Scenario,
  ScenarioInput,
  ScanSummary,
  Sweep,
  UploadProgress,
} from "./types";

const notFound = (what: string): ApiError =>
  new ApiError({
    type: "about:blank",
    title: "Not found",
    status: 404,
    detail: `${what} was not found.`,
  });

const keys: AgentKey[] = [...mockAgentKeys];
const grants: Grant[] = [...mockGrants];
let definitionSet = mockDefinitionSet;
const scenarios: Scenario[] = structuredClone(mockScenarios);

/** The evaluation of a scenario body with the prices that people entered for the project. */
const evaluateMock: typeof evaluateListed = (input, scenarioId, graph) =>
  withOwnPrices(evaluateListed(input, scenarioId, graph), graph);

/** Whether a scenario body matches the saved scenario, so its stored evaluation applies. */
function sameContent(saved: Scenario, input: ScenarioInput): boolean {
  const content = (s: ScenarioInput) =>
    JSON.stringify([
      s.overrides,
      s.toggles,
      s.added_resources,
      s.unknown_fills,
      s.usage ?? {},
      s.load_inputs,
      s.pricing_adjustments,
    ]);
  return content(saved) === content(input);
}

/** CSV export of a mock evaluation, in the server's column order. */
function exportCsv(scenario: Scenario): string {
  const evaluation = evaluateMock(scenario, scenario.id, mockGraph);
  const cell = (v: string | number | null) => {
    const s = v === null ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const rows = evaluation.estimate.line_items.map((li) =>
    [
      li.address,
      mockGraph.resources.find((r) => r.address === li.address)?.type ?? "",
      li.component_id,
      li.category,
      li.quantity,
      li.unit,
      li.unit_price,
      li.monthly,
      li.state,
      li.reason,
      li.sku,
    ]
      .map(cell)
      .join(","),
  );
  return [
    "address,type,component,category,quantity,unit,unit_price_usd,monthly_usd,state,reason,sku",
    ...rows,
  ].join("\n");
}

const CATALOG_OPTIONS: Record<string, string[]> = {
  "aws_db_instance.instance_class": ["db.t3.medium", "db.m6g.large", "db.r6g.large"],
  "aws_instance.instance_type": ["t3.large", "t3.xlarge"],
};

function randomKey(): string {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(28));
  return `swk_7f3a_${Array.from(bytes, (b) => alphabet[b % alphabet.length] ?? "A").join("")}`;
}

function validate(yaml: string): Diagnostic[] {
  const doc = parseDocument(yaml);
  if (doc.errors.length) {
    return doc.errors.map((e) => ({
      path: "",
      severity: "error",
      message: e.message.split("\n")[0] ?? "YAML error",
    }));
  }
  const known = new Set(mockGraph.resources.map((r) => r.address.replace(/\[\d+\]$/, "[*]")));
  const out: Diagnostic[] = [];
  const js: unknown = doc.toJS({ maxAliasCount: 0 });
  const relations = (js as { relations?: unknown } | null)?.relations;
  if (Array.isArray(relations)) {
    relations.forEach((rel: unknown, i) => {
      const to = (rel as { to?: unknown }).to;
      if (
        typeof to === "string" &&
        !known.has(to) &&
        !mockGraph.resources.some((r) => r.address === to)
      ) {
        out.push({
          path: `relations[${i}].to`,
          severity: "warning",
          message: `relations[${i}].to matches no resource in Scan 14. The relation is kept and its demand shows as unserved.`,
        });
      }
    });
  }
  return out;
}

/** A provider region as the server accepts it, for example ap-south-1. */
const REGION = /^[a-z][a-z0-9-]{1,39}$/;

/** Returns the project when the mock user holds `permission` on it, as the server checks. */
function mustManage(projectId: string, permission: Permission) {
  const p = mockProjects.find((x) => x.id === projectId);
  if (!p) throw notFound("The project");
  if (!p.my_permissions.includes(permission))
    throw new ApiError({
      type: "about:blank",
      title: "Forbidden",
      status: 403,
      detail: "Your role does not allow this action on the project.",
    });
  return p;
}

const unprocessable = (detail: string): ApiError =>
  new ApiError({ type: "about:blank", title: "Unprocessable", status: 422, detail });

/** The mock scan, refusing a caller without `permission` on its project. */
function mockScan(scanId: string, permission: Permission): ScanSummary {
  const scan = mockScans.find((s) => s.id === scanId);
  if (!scan) throw notFound("The scan");
  mustManage("prj_7f3a", permission);
  return scan;
}

const labelOf = (s: ScanSummary) => s.name ?? `Scan #${String(s.number)}`;

/** The sweep points the engine computes first: both ends, the middle and the quarters. */
const COARSE_SWEEP_POINTS = [0, 4, 9, 14, 19];

function coarseSweep(sweep: Sweep): Sweep {
  const keep = (i: number) => COARSE_SWEEP_POINTS.includes(i);
  return {
    ...sweep,
    scales: sweep.scales.filter((_, i) => keep(i)),
    series: sweep.series.map((s) => ({
      ...s,
      utilisation: s.utilisation.filter((_, i) => keep(i)),
    })),
    monthly_cost: sweep.monthly_cost.filter((_, i) => keep(i)),
    ...(sweep.unpriced ? { unpriced: sweep.unpriced.filter((_, i) => keep(i)) } : {}),
  };
}

export const mockSource: ApiSource = {
  ...mockAccountSource,
  projects: (org) =>
    delay(mockProjects.filter((p) => mockMe.orgs.find((o) => o.slug === org)?.id === p.org_id)),
  createProject: async (orgId, name, slug) => {
    if (mockProjects.some((p) => p.org_id === orgId && p.slug === slug)) {
      throw new ApiError({
        type: "about:blank",
        title: "Conflict",
        status: 409,
        detail: "A project with this slug exists in the organisation. Choose another.",
      });
    }
    const base = mockProjects[0];
    if (!base) throw notFound("The project");
    const project = {
      ...structuredClone(base),
      id: `prj_${slug}`,
      org_id: orgId,
      slug,
      name,
      summary: "No scans yet",
      latest_scan: null,
      baseline: null,
      last_agent_contact: null,
      settings: {
        retain_uploads: false,
        apply_free_allowances: true,
        month_hours: 730,
        accept_agent_code: false,
        discounts: {},
        commitments: [],
        display_currency: "USD" as const,
        estimate_month: 1,
      },
      mine: true,
    };
    mockProjects.push(project);
    return delay(project);
  },
  updateProjectSettings: async (projectId, settings) => {
    const p = mockProjects.find((x) => x.id === projectId);
    if (!p) throw notFound("The project");
    if (!p.my_permissions.includes("project.settings.update"))
      throw new ApiError({
        type: "about:blank",
        title: "Forbidden",
        status: 403,
        detail: "Your role does not allow this action on the project.",
      });
    const percents = [
      ...Object.values(settings.discounts ?? {}),
      ...(settings.commitments ?? []).map((c) => c.coverage_percent),
    ];
    if (percents.some((v) => !(Number(v) >= 0 && Number(v) <= 100)))
      throw new ApiError({
        type: "about:blank",
        title: "Unprocessable",
        status: 422,
        detail: "One of the settings is not valid.",
      });
    const regions = Object.values(settings.default_regions ?? {});
    if (regions.some((r) => !REGION.test(r)))
      throw new ApiError({
        type: "about:blank",
        title: "Unprocessable",
        status: 422,
        detail: "One of the settings is not valid.",
      });
    const month = settings.estimate_month;
    const shares = Object.values(settings.viewers ?? {});
    const total = shares.reduce((a, b) => a + b, 0);
    if (
      (month !== undefined && !(Number.isInteger(month) && month >= 1 && month <= 120)) ||
      shares.some((v) => !(v >= 0 && v <= 1)) ||
      (shares.length > 0 && Math.abs(total - 1) > 0.001)
    )
      throw new ApiError({
        type: "about:blank",
        title: "Unprocessable",
        status: 422,
        detail: "One of the settings is not valid.",
      });
    p.settings = { ...p.settings, ...settings };
    return delay(p);
  },
  renameProject: async (projectId, name) => {
    const p = mustManage(projectId, "project.settings.update");
    p.name = name;
    return delay(p);
  },
  deleteProject: async (projectId) => {
    mustManage(projectId, "project.delete");
    const i = mockProjects.findIndex((x) => x.id === projectId);
    mockProjects.splice(i, 1);
    await delay(null);
  },
  project: async (_org, slug) => {
    const p = mockProjects.find((x) => x.slug === slug);
    if (!p) throw notFound("The project");
    return delay(p);
  },
  scans: (projectId) =>
    delay(projectId === "prj_7f3a" ? structuredClone(mockScans) : ([] as ScanSummary[])),
  renameScan: async (scanId, name) => {
    const scan = mockScan(scanId, "scan.update");
    const cleaned = name?.trim() ? name.trim() : null;
    if (cleaned && cleaned.length > 200) throw unprocessable("Use up to 200 characters.");
    scan.name = cleaned;
    scan.label = labelOf(scan);
    return delay(structuredClone(scan));
  },
  deleteScan: async (scanId) => {
    const scan = mockScans.find((s) => s.id === scanId);
    if (!scan) throw notFound("The scan");
    const own = scan.created_by_user_id === mockMe.id;
    mustManage("prj_7f3a", own ? "scan.create" : "scan.delete");
    mockScans.splice(mockScans.indexOf(scan), 1);
    for (const s of mockScans) if (s.parent_id === scanId) s.parent_id = null;
    await delay(null);
  },
  scanFiles: async (scanId) => {
    const scan = mockScan(scanId, "scan.create");
    return delay(mockFiles(scan.id, scan.source));
  },
  scanFile: async (scanId, path) => {
    mockScan(scanId, "scan.create");
    const text = mockFileText(scanId, path);
    if (text === undefined) {
      if (hasMockFile(scanId, path)) throw unprocessable("The file is too large or is not text.");
      throw notFound("The file");
    }
    return delay(text, 120);
  },
  reviseScan: async (scanId, revision) => {
    const parent = mockScan(scanId, "scan.create");
    const files = mockFiles(parent.id, parent.source);
    if (!files.available) {
      throw new ApiError({
        type: "about:blank",
        title: "Conflict",
        status: 409,
        detail:
          files.reason === "agent"
            ? "The agent sent only the parsed result; re-scan with the agent instead."
            : "This scan's files are not kept, so it cannot be edited.",
      });
    }
    const other =
      revision.environment !== undefined && revision.environment !== (parent.environment ?? "");
    if (!revision.changes.length && !revision.deleted.length && !other)
      throw unprocessable("Nothing was changed.");
    for (const c of revision.changes) {
      const problem = sourcePathProblem(c.path);
      if (problem) throw unprocessable(problem);
      if (new TextEncoder().encode(c.content).length > MOCK_EDITABLE_LIMIT)
        throw unprocessable(`${c.path} is larger than 1 MiB.`);
    }
    for (const d of revision.deleted)
      if (!hasMockFile(parent.id, d)) throw unprocessable(`There is no file ${d} to delete.`);
    const number = Math.max(...mockScans.map((s) => s.number), 16) + 1;
    const name = revision.name?.trim() ? revision.name.trim() : null;
    const created: ScanSummary = {
      ...parent,
      id: `scan_${String(number)}`,
      number,
      name,
      label: name ?? `Scan #${String(number)}`,
      parent_id: parent.id,
      environment: other ? (revision.environment ?? null) : (parent.environment ?? null),
      created_by_user_id: mockMe.id,
      source: "upload",
      status: "queued",
      resource_count: null,
      monthly: null,
      unpriced: 0,
      coverage: null,
      first_bottleneck: null,
      error: null,
      created_at: new Date().toISOString(),
      created_by: mockMe.name,
    };
    storeMockRevision(parent.id, created.id, revision.changes, revision.deleted);
    mockScans.unshift(created);
    return delay(structuredClone(created), 400);
  },
  scanEnvironments: (scanId) => delay(mockEnvironmentsOf(scanId)),
  uploadEnvironments: async (_projectId, file) => delay(await environmentsInZip(file)),
  uploadProgress: (projectId) => delay(projectId === "prj_7f3a" ? mockUpload : null),
  upload: async (projectId, file, onProgress, place = {}) => {
    const LIMIT = 200 * 1024 * 1024;
    if (file.size > LIMIT) {
      throw new ApiError({
        type: "about:blank",
        title: "Content too large",
        status: 413,
        detail: `This archive is ${String(Math.ceil(file.size / 1024 / 1024))} MiB and the limit is 200 MiB. Leave out build output and vendored modules, then upload again.`,
      });
    }
    const p: UploadProgress = {
      file_name: file.name,
      size_bytes: file.size,
      uploaded_bytes: 0,
      scan_number: Math.max(...mockScans.map((s) => s.number)) + 1,
      started_at: new Date().toISOString(),
      stages: [
        { id: "uploaded", label: "Uploaded", state: "active" },
        { id: "extracted", label: "Extracted", state: "waiting" },
        { id: "parsing", label: "Parsing", state: "waiting" },
        { id: "graph", label: "Building graph", state: "waiting" },
        { id: "evaluating", label: "Evaluating", state: "waiting" },
      ],
    };
    const step = LATENCY ? 90 : 0;
    for (let i = 1; i <= 8; i++) {
      await delay(null, step);
      onProgress({ ...p, uploaded_bytes: Math.round((file.size * i) / 8) });
    }
    p.uploaded_bytes = file.size;
    for (let i = 0; i < p.stages.length; i++) {
      p.stages = p.stages.map((s, j) => ({
        ...s,
        state: j <= i ? "done" : j === i + 1 ? "active" : "waiting",
      }));
      p.calc = null;
      onProgress(structuredClone(p));
      if (p.stages[i + 1]?.id === "evaluating") {
        // The baseline's evaluation with its sweep, step by step, as the server reports it.
        const plan = { resources: mockGraph.resources.length, checks: 6, sweepPoints: 20 };
        await playProgress(plan, step * 60, (calc) => {
          onProgress({ ...structuredClone(p), calc });
        });
      } else {
        await delay(null, step * 5);
      }
    }
    if (projectId === "prj_7f3a") {
      const made = recordUpload(
        place.branch ?? "main",
        place.message ?? null,
        place.newHistory ?? false,
      );
      p.scan_id = made.id;
      p.scan_number = made.number;
      onProgress(structuredClone(p));
    }
    return structuredClone(p);
  },
  graph: (scanId) => {
    const example = scalingExample(scanId);
    if (example) return exampleGraph(example);
    return scanId === SHOP_SCAN_ID
      ? shopGraph()
      : scanId === mockGraph.scan_id
        ? delay(mockGraph)
        : Promise.reject(notFound("The scan"));
  },
  scenarios: (scanId) =>
    delay(
      structuredClone(
        scalingExample(scanId)?.scenarios ?? (scanId === SHOP_SCAN_ID ? shopScenarios : scenarios),
      ),
    ),
  createScenario: (scanId, name, input) => {
    const created: Scenario = {
      ...structuredClone(input),
      id: `scn_${String(Date.now())}`,
      scan_id: scanId,
      name,
      is_baseline: false,
      version: "1",
    };
    scenarios.push(created);
    return delay(structuredClone(created));
  },
  saveScenario: async (scenario, input) => {
    const i = scenarios.findIndex((s) => s.id === scenario.id);
    const stored = scenarios[i];
    if (!stored) throw notFound("The scenario");
    if (stored.version !== scenario.version) {
      throw new ScenarioConflictError(
        {
          type: "about:blank",
          title: "Conflict",
          status: 409,
          code: "version_conflict",
          detail: "Someone else changed this scenario after you opened it.",
        },
        structuredClone(stored),
      );
    }
    const saved: Scenario = {
      ...stored,
      ...structuredClone(input),
      version: String(Number(stored.version) + 1),
    };
    scenarios[i] = saved;
    return delay(structuredClone(saved));
  },
  deleteScenario: async (scenarioId) => {
    const i = scenarios.findIndex((s) => s.id === scenarioId && !s.is_baseline);
    if (i >= 0) scenarios.splice(i, 1);
    await delay(null);
  },
  exportScenario: async (scenarioId, format) => {
    const scenario = scenarios.find((s) => s.id === scenarioId);
    if (!scenario) throw notFound("The scenario");
    await delay(null);
    if (format === "csv") return new Blob([exportCsv(scenario)], { type: "text/csv" });
    const evaluation = evaluateMock(scenario, scenario.id, mockGraph);
    return new Blob([JSON.stringify({ scenario, evaluation }, null, 2)], {
      type: "application/json",
    });
  },
  evaluate: async (scanId, scenarioId, input: ScenarioInput, options = {}) => {
    if (scanId === SHOP_SCAN_ID) return delay(await shopEvaluation(scenarioId), LATENCY);
    const example = scalingExample(scanId);
    if (example) return delay(await exampleEvaluation(example, scenarioId), LATENCY);
    const played = evaluateMock(input, scenarioId, mockGraph);
    const full: Evaluation = {
      ...played,
      load: { ...played.load, latency: latencyMock(played.load) },
      timeline: timelineMock(played, input.load_inputs.load_profile),
    };
    // Like the server: a saved scenario's stored evaluation has its sweep; an edit is
    // evaluated without one unless asked, and the sweep is the slow part.
    const stored = scenarios.find((s) => s.id === scenarioId);
    const sweep = options.sweep === true || (stored !== undefined && sameContent(stored, input));
    const result: Evaluation = sweep
      ? full
      : { ...full, sweep_status: "not_requested", load: { ...full.load, sweep: null } };
    if (!options.onProgress) return delay(result, LATENCY * 2);
    const plan = {
      resources: mockGraph.resources.length,
      checks: full.load.bottlenecks.length,
      sweepPoints: options.sweep ? 20 : 0,
    };
    const coarse = full.load.sweep;
    await playProgress(
      plan,
      options.sweep ? LATENCY * 30 : LATENCY * 2,
      options.onProgress,
      options.signal,
      // Like the server: the sweep's ends, middle and quarters arrive first.
      options.sweep && options.onPartialSweep && coarse
        ? (done) => {
            if (done === COARSE_SWEEP_POINTS.length) options.onPartialSweep?.(coarseSweep(coarse));
          }
        : undefined,
    );
    return structuredClone(result);
  },
  compare: (_scanId, a, b) =>
    delay(
      compareMock(evaluateMock(a, a.id, mockGraph), evaluateMock(b, b.id, mockGraph), [
        a.name,
        b.name,
      ]),
    ),
  suggestClass: (_scanId, input, address) =>
    delay(suggestMock(input, "draft", mockGraph, address), LATENCY * 2),
  unknowns: () => delay(mockUnknowns),
  catalogOptions: (type, attribute) => delay(CATALOG_OPTIONS[`${type}.${attribute}`] ?? []),
  definitionSet: (projectId) => {
    const example = scalingExampleOf(projectId);
    if (example) return exampleDefinitions(example);
    return projectId === SHOP_PROJECT_ID ? shopDefinitions() : delay(definitionSet);
  },
  validateDefinitions: (yaml) => delay(validate(yaml)),
  saveDefinitions: (projectId, _setId, yaml, message) => {
    if (projectId === "prj_7f3a")
      addLoadVersion(
        message ?? "Edited in the script editor",
        lineDiff(definitionSet.source_yaml, yaml),
      );
    const next = (definitionSet.versions[0]?.version ?? 0) + 1;
    definitionSet = {
      ...definitionSet,
      source_yaml: yaml,
      versions: [
        {
          id: `dsv_${String(next)}`,
          version: next,
          created_at: new Date().toISOString(),
          created_by: "CJ",
        },
        ...definitionSet.versions,
      ],
    };
    return delay(definitionSet);
  },
  grants: () => delay(grants),
  addGrant: async (_projectId, subjectId, role) => {
    const subject = mockDirectory.find((d) => d.id === subjectId);
    if (!subject) throw notFound("That person or team");
    const grant: Grant = {
      id: `g_${subjectId}`,
      subject_type: subject.subject_type,
      label: subject.label,
      detail: subject.detail,
      role,
      implicit: false,
      granted_at: new Date().toISOString(),
      granted_by: "CJ",
    };
    grants.push(grant);
    return delay(grant);
  },
  updateGrant: async (_projectId, grantId, role) => {
    const g = grants.find((x) => x.id === grantId);
    if (!g || g.implicit) throw notFound("That grant");
    g.role = role;
    return delay(g);
  },
  removeGrant: async (_projectId, grantId) => {
    const i = grants.findIndex((x) => x.id === grantId && !x.implicit);
    if (i >= 0) grants.splice(i, 1);
    await delay(null);
  },
  directory: () => delay(mockDirectory.filter((d) => !grants.some((g) => g.id === `g_${d.id}`))),
  agentKeys: () => delay(keys),
  createAgentKey: async (_projectId, name, days = 90, scopes = ["scan.submit"]) => {
    if (scopes.length === 0)
      throw new ApiError({
        type: "about:blank",
        title: "Unprocessable",
        status: 422,
        detail: "An agent key needs at least one scope.",
      });
    const key = randomKey();
    const created: CreatedAgentKey = {
      id: `k_${String(keys.length + 1)}`,
      name,
      prefix: key.slice(0, 12),
      key,
      expires_at: new Date(Date.now() + days * 86_400_000).toISOString(),
      revoked_at: null,
      last_used_at: null,
      last_used_ip: null,
      created_by: "CJ",
      scopes: [...new Set(scopes)].sort(),
    };
    const { key: _secret, ...stored } = created;
    keys.splice(1, 0, stored);
    return delay(created);
  },
  stopAgentChanges: async (_projectId, keyId) => {
    const k = keys.find((x) => x.id === keyId);
    if (k) k.scopes = k.scopes.filter((s) => s !== "project.settings");
    await delay(null);
  },
  revokeAgentKey: async (_projectId, keyId) => {
    const k = keys.find((x) => x.id === keyId);
    if (k) k.revoked_at = new Date().toISOString();
    await delay(null);
  },
  audit: () => delay(mockAudit),
};
