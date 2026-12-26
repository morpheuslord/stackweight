/**
 * A project's history: scans on branches, changes between any two of them, deployments, load
 * versions, request flow, and approving a sign-in from a terminal.
 *
 * `ref` is a scan id, a number, a short id, a branch name or a tag, as in the agent.
 */
import { MOCK_MODE } from "../env";
import { GONE_BRANCH, num, toDeployment, toGraph, toScan } from "./adapters";
import { jsonClient, type JsonClient, type Query } from "./json-client";
import { mockHistory } from "./mock-history";
import type {
  Branch,
  BranchState,
  Change,
  ChangeAnswer,
  ChartMetric,
  ChartPoint,
  CodeChange,
  ConnectedTerminal,
  DeviceAnswer,
  DeviceRequest,
  DiagramChange,
  DiffLine,
  FlowTry,
  HistoryChart,
  HistoryPage,
  HistoryRow,
  LoadChange,
  LoadVersion,
  MergeChoices,
  MergeResult,
  RequestFlow,
  ResourceLife,
  ScanSummary,
  Schema,
  SystemSettings,
  SystemView,
} from "./types";

export interface HistoryFilter {
  branch?: string | undefined;
  events?: boolean | undefined;
  cursor?: string | undefined;
  limit?: number | undefined;
}

export interface MergeRequest {
  from: string;
  into: string;
  message: string;
  choices?: MergeChoices;
  /** Work it out without recording anything. */
  dryRun?: boolean;
}

export interface HistorySource {
  history(projectId: string, filter?: HistoryFilter): Promise<HistoryPage>;
  chart(projectId: string, metric: ChartMetric): Promise<HistoryChart>;
  /** `pending` while the server works it out; ask again. */
  change(projectId: string, from: string, to: string, sameInputs: boolean): Promise<ChangeAnswer>;
  code(projectId: string, from: string, to: string): Promise<CodeChange>;
  diagram(projectId: string, from: string, to: string): Promise<DiagramChange>;
  resource(projectId: string, address: string, branch?: string): Promise<ResourceLife>;

  branches(projectId: string): Promise<Branch[]>;
  createBranch(projectId: string, name: string, from: string): Promise<Branch>;
  updateBranch(branchId: string, patch: { name?: string; state?: BranchState }): Promise<Branch>;
  /** `force` also when no other branch has its scans. */
  deleteBranch(branchId: string, force?: boolean): Promise<void>;
  merge(projectId: string, request: MergeRequest): Promise<MergeResult>;
  tag(projectId: string, name: string, scan: string): Promise<void>;
  untag(projectId: string, name: string): Promise<void>;
  /** A new scan on a branch with an earlier one's content. */
  restore(projectId: string, scan: string, branch: string, message?: string): Promise<ScanSummary>;

  deployments(projectId: string): Promise<SystemView>;
  /** `version` is the settings' version it was read with; somebody else's change is a 412. */
  saveDeployments(
    projectId: string,
    settings: SystemSettings,
    version: number,
  ): Promise<SystemView>;
  flow(scanId: string, action?: string, attempt?: FlowTry): Promise<RequestFlow>;
  loadVersions(projectId: string): Promise<LoadVersion[]>;
  loadChange(projectId: string, from: number, to: number): Promise<LoadChange>;
  /** Saves an earlier version's text as the newest one. */
  restoreLoad(version: LoadVersion): Promise<void>;

  device(userCode: string): Promise<DeviceRequest>;
  answerDevice(answer: DeviceAnswer): Promise<void>;
  /** The person's own terminals that can still get in. */
  terminals(): Promise<ConnectedTerminal[]>;
  disconnect(id: string): Promise<void>;
}

/**
 * Reads every field of money (`usd`, `delta_usd`, `total_usd`, ...) from decimal text to a
 * number, however deep. A null stays null.
 */
export function readMoney(value: unknown): unknown {
  const walk = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(walk);
    if (v === null || typeof v !== "object") return v;
    return Object.fromEntries(
      Object.entries(v).map(([k, x]) =>
        (k === "usd" || k.endsWith("_usd")) && (typeof x === "string" || typeof x === "number")
          ? [k, num(x)]
          : [k, walk(x)],
      ),
    );
  };
  return walk(value);
}

const NOBODY = { name: "", kind: "user" as const };

const toBranch = (b: Schema<"BranchOut">): Branch => ({
  id: b.id,
  name: b.name,
  head: b.head ? toScan(b.head) : null,
  from: b.from_scan_id,
  from_number: b.from_number,
  scans: b.scans,
  ahead: b.ahead,
  behind: b.behind,
  delta_usd: num(b.delta_usd),
  holds_users: b.holds_users,
  state: b.state,
  merged_into: b.merged_into,
  merged_number: b.merged_into_number,
  protected: b.protected,
});

const toRow = (r: Schema<"HistoryOut">["rows"][number]): HistoryRow =>
  r.kind === "scan"
    ? {
        kind: "scan",
        scan: toScan(r.scan),
        delta_usd: num(r.delta_usd),
        headline: r.headline,
        total_usd: num(r.total_usd),
        comparison: r.comparison,
      }
    : {
        kind: r.kind,
        id: r.id,
        at: r.at,
        title: r.title,
        detail: r.detail,
        by: r.by,
        delta_usd: num(r.delta_usd),
      };

const toPoint = (p: Schema<"HistoryPointOut">): ChartPoint => ({
  ref: p.ref,
  number: p.number,
  kind: p.kind,
  at: p.at,
  branch: p.branch ?? GONE_BRANCH,
  value: p.value,
  title: null,
});

/** What an answer may leave out, because it is the default. */
const STEP = {
  caused_by: null,
  attributes: [],
  file: null,
  line: null,
  deployment: null,
  count: 1,
};
const RESOURCE = {
  before_address: null,
  deployment: null,
  before_usd: null,
  after_usd: null,
  attributes: [],
  steps: [],
};
const CHANGE = { steps: [], resources: [], deployments: [], scenes: [], grouped: false };

/** A comparison as the screens read it: money as numbers and no list missing. */
export function toChange(raw: Schema<"Change">): Change {
  const c = { ...CHANGE, ...(readMoney(raw) as Change) };
  return {
    ...c,
    steps: c.steps.map((s) => ({ ...STEP, ...s })),
    resources: c.resources.map((r) => ({ ...RESOURCE, ...r })),
  };
}

/** Both versions on one graph. Links have no id of their own, so they get one here. */
function toDiagram(d: Schema<"ChangeDiagram">): DiagramChange {
  const graph = toGraph("", {
    resources: d.resources,
    edges: d.edges,
    groups: d.groups,
    security_group_hulls: d.security_group_hulls,
  });
  return {
    ...graph,
    changes: Object.fromEntries(
      d.resources.map((r) => [
        r.address,
        {
          status: r.status,
          before_usd: num(r.before_usd),
          after_usd: num(r.after_usd),
          deployment: r.deployment ?? null,
        },
      ]),
    ),
    // toGraph keeps the order of the links.
    edge_changes: Object.fromEntries(
      d.edges.flatMap((e, i) => {
        const id = graph.edges[i]?.id;
        return id && e.status !== "same" ? [[id, e.status]] : [];
      }),
    ),
    traffic: d.traffic,
    // Each side's figures are for the users of its own load definition.
    traffic_users: null,
  };
}

function toSystem(s: Schema<"DeploymentsOut">): SystemView {
  const set = s.settings;
  return {
    total_usd: num(s.total_usd),
    shared_usd: num(s.shared_usd),
    scan: s.number,
    scan_id: s.scan_id,
    read_at: s.read_at,
    version: s.version,
    settings: {
      roles: set.roles ?? {},
      copy_of: set.copy_of ?? {},
      order: set.order ?? [],
      clusters: set.clusters ?? {},
      owners: set.owners ?? {},
      names: set.names ?? {},
    },
    deployments: s.deployments.map((d) => ({
      ...toDeployment(d),
      usd: num(d.total_usd),
      resources: d.resources,
      cluster: d.cluster,
      uses: d.uses,
      scaling: d.scaling,
    })),
    overlaps: s.overlaps.map((o) => ({ ...o, usd: num(o.usd) })),
    crossings: s.crossings.map((c) => ({
      source: c.source,
      target: c.target,
      gb_month: c.gb_per_month,
      delay_ms: c.adds_ms,
      usd: num(c.usd),
    })),
  };
}

const linesOf = (hunks: Schema<"CodeHunk">[]): DiffLine[] =>
  hunks.flatMap((h) =>
    h.lines.filter((l) => l.op !== " ").map((l) => ({ op: l.op, text: l.text })),
  );

const toLoadVersion = (v: Schema<"LoadVersionOut">): LoadVersion => ({
  id: v.id,
  set: v.set_id,
  version: v.version,
  message: v.message,
  at: v.at,
  author: v.author ?? NOBODY,
  lines: linesOf(v.diff),
  used_by: v.used_by.map((s) => s.number),
  delta_usd: num(v.delta_usd),
  holds_before: v.holds_before,
  holds_after: v.holds_after,
  current: v.in_use,
});

const toFlow = (f: Schema<"FlowOut">): RequestFlow => ({
  actions: f.actions,
  action: f.action,
  title: f.title,
  scale: f.scale,
  per_s: f.per_s,
  inputs: f.inputs.map((i) => ({ ...i, unit: i.unit ?? null })),
  hops: f.hops.map((h) => ({
    id: h.id,
    parent: h.parent,
    level: h.level,
    kind: h.kind,
    address: h.address,
    label: h.label,
    deployment: h.deployment,
    provider: h.provider,
    calls: h.calls,
    per_s: h.per_s,
    detail: h.detail,
    used: h.used,
    limit: h.limit
      ? { ...h.limit, demand: h.limit.demand ?? null, capacity: h.limit.capacity ?? null }
      : null,
    delay_ms: h.adds_ms,
    waits: h.waits,
    usd: num(h.usd),
    fixed: h.fixed,
  })),
  total_usd: num(f.total_usd),
  calls_per_s: f.calls_per_s,
  over: f.over,
  notes: f.notes,
  waited_ms: f.waited_ms,
  answer: f.answer ?? null,
  unpriced: f.unpriced,
});

const enc = encodeURIComponent;

export function createHttpHistory(client: JsonClient): HistorySource {
  const get = async <T>(path: string, query?: Query) =>
    (await client.send("GET", path, query ? { query } : {})).data as T;
  const send = async <T>(
    method: "POST" | "PUT" | "PATCH" | "DELETE",
    path: string,
    options?: Parameters<JsonClient["send"]>[2],
  ) => (await client.send(method, path, options)).data as T;
  const project = (id: string) => `/projects/${enc(id)}`;
  return {
    history: async (projectId, filter = {}) => {
      const d = await get<Schema<"HistoryOut">>(`${project(projectId)}/history`, {
        branch: filter.branch,
        events: filter.events ?? true,
        cursor: filter.cursor,
        limit: filter.limit ?? 50,
      });
      return { branches: d.branches.map(toBranch), rows: d.rows.map(toRow), next: d.next };
    },
    chart: async (projectId, metric): Promise<HistoryChart> => {
      const d = await get<Schema<"HistoryChartOut">>(`${project(projectId)}/history/chart`, {
        metric,
      });
      return { needs: d.needs, points: d.points.map(toPoint) };
    },
    change: async (projectId, from, to, sameInputs) => {
      const r = await client.send("GET", `${project(projectId)}/changes`, {
        query: { from, to, same_inputs: sameInputs },
      });
      if (r.status === 202) {
        const p = r.data as Schema<"ChangePendingOut">;
        return { state: "pending", job: p.job, progress: p.progress };
      }
      return { state: "done", change: toChange(r.data as Schema<"Change">) };
    },
    code: async (projectId, from, to) =>
      readMoney(await get(`${project(projectId)}/changes/code`, { from, to })) as CodeChange,
    diagram: async (projectId, from, to) =>
      toDiagram(await get(`${project(projectId)}/changes/diagram`, { from, to })),
    resource: async (projectId, address, branch) => {
      const d = await get<Schema<"ResourceVersionOut">[]>(
        `${project(projectId)}/resources/history`,
        { address, branch },
      );
      return {
        address,
        versions: d.map((v) => ({
          id: v.version,
          kind: v.kind,
          scan: v.scan_id,
          number: v.number,
          branch: v.branch ?? GONE_BRANCH,
          author: v.author ?? NOBODY,
          at: v.at,
          usd: num(v.usd),
          status: v.status,
          title: v.title,
          attributes: v.attributes as ResourceLife["versions"][number]["attributes"],
        })),
      };
    },

    branches: async (projectId) =>
      (await get<Schema<"BranchOut">[]>(`${project(projectId)}/branches`)).map(toBranch),
    createBranch: async (projectId, name, from) =>
      toBranch(await send("POST", `${project(projectId)}/branches`, { body: { name, from } })),
    updateBranch: async (branchId, patch) =>
      toBranch(await send("PATCH", `/branches/${enc(branchId)}`, { body: patch })),
    deleteBranch: async (branchId, force) => {
      await send("DELETE", `/branches/${enc(branchId)}`, { query: { force: force || undefined } });
    },
    merge: async (projectId, r) => {
      const d = await send<Schema<"MergeOut">>("POST", `${project(projectId)}/merges`, {
        body: {
          from: r.from,
          into: r.into,
          message: r.message,
          choices: r.choices ?? {},
          dry_run: r.dryRun ?? false,
        },
      });
      return {
        conflicts: d.conflicts.map((c) => ({
          what: c.key,
          detail: c.detail,
          ours: c.ours,
          theirs: c.theirs,
        })),
        change: d.change ? toChange(d.change) : null,
        scan: d.scan ? toScan(d.scan) : null,
      };
    },
    tag: async (projectId, name, scan) => {
      await send("PUT", `${project(projectId)}/tags/${enc(name)}`, { body: { scan } });
    },
    untag: async (projectId, name) => {
      await send("DELETE", `${project(projectId)}/tags/${enc(name)}`);
    },
    restore: async (projectId, scan, branch, message) =>
      toScan(
        await send("POST", `${project(projectId)}/restores`, {
          body: { scan, branch, ...(message ? { message } : {}) },
        }),
      ),

    deployments: async (projectId) => toSystem(await get(`${project(projectId)}/deployments`)),
    saveDeployments: async (projectId, settings, version) =>
      toSystem(
        await send("PUT", `${project(projectId)}/deployments`, {
          body: settings,
          headers: { "If-Match": `"${String(version)}"` },
        }),
      ),
    flow: async (scanId, action, attempt) =>
      toFlow(
        await get(`/scans/${enc(scanId)}/flow`, {
          action,
          scale: attempt?.scale ?? 1,
          set: Object.entries(attempt?.inputs ?? {}).map(([k, v]) => `${k}=${String(v)}`),
        }),
      ),
    loadVersions: async (projectId) =>
      (await get<Schema<"LoadVersionOut">[]>(`${project(projectId)}/load/versions`)).map(
        toLoadVersion,
      ),
    loadChange: async (projectId, from, to): Promise<LoadChange> => {
      const d = await get<Schema<"LoadChangeOut">>(`${project(projectId)}/load/changes`, {
        from: String(from),
        to: String(to),
      });
      return {
        before: d.before,
        after: d.after,
        lines: linesOf(d.diff),
        keys: d.keys,
        scan: d.scan?.number ?? null,
        before_usd: num(d.before_usd),
        after_usd: num(d.after_usd),
        delta_usd: num(d.delta_usd),
        holds_before: d.holds_before,
        holds_after: d.holds_after,
      };
    },
    restoreLoad: async (v) => {
      const old = await get<Schema<"DefinitionVersionOut">>(
        `/definition-sets/${enc(v.set)}/versions/${String(v.version)}`,
      );
      await send("PUT", `/definition-sets/${enc(v.set)}`, {
        body: { source_yaml: old.source_yaml, message: `Bring back v${String(v.version)}` },
      });
    },

    device: async (code): Promise<DeviceRequest> =>
      send("POST", "/auth/device/lookup", { body: { user_code: code } }),
    answerDevice: async (a) => {
      await send("POST", "/auth/device/decide", {
        body: {
          user_code: a.code,
          approve: a.approve,
          ...(a.changes ? { allow_changes: true } : {}),
          ...(a.totp ? { totp_code: a.totp } : {}),
        },
      });
    },
    terminals: async () =>
      (await get<Schema<"AgentKeyOut">[]>("/auth/agent-keys"))
        .filter((k) => !k.revoked_at)
        .map((k) => ({
          id: k.id,
          name: k.name,
          created_at: k.created_at,
          last_used_at: k.last_used_at,
          expires_at: k.expires_at,
          changes: k.scopes.includes("project.settings"),
        })),
    disconnect: async (id) => {
      await send("DELETE", `/auth/agent-keys/${enc(id)}`);
    },
  };
}

let http: HistorySource | null = null;

/** Mock mode answers from lib/mocks/history; otherwise the server does. */
export const history: HistorySource = MOCK_MODE
  ? mockHistory
  : new Proxy({} as HistorySource, {
      get: (_t, name) => Reflect.get((http ??= createHttpHistory(jsonClient())), name) as unknown,
    });
