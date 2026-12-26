/**
 * Turns the server's load result (`EvaluationOut.load`, the core engine's LoadResult) and
 * sweep into the load view the lenses, charts and inspector draw from. Pure functions.
 *
 * The server's result keys demand by resource and dimension, lists bottlenecks with
 * saturation scales, and records every figure in a derivation trace. Driver values and action
 * rates have no field of their own there, so they are read from the trace nodes the engine
 * adds for them ("driver <name>: ..." and "action <name> rate"). The division matrix does not
 * say which driver caused an action, so division links carry no driver.
 */
import { count } from "../format";
import type {
  Benchmark,
  Bottleneck,
  DimensionLoad,
  Division,
  DivisionLink,
  DriverValue,
  EdgeLoad,
  LoadHop,
  LoadResult,
  RequestPath,
  ResourceLoad,
  Schema,
  Sweep,
  TraceNode,
} from "./types";

type ServerLoad = Schema<"LoadResult">;
type ServerTrace = ServerLoad["trace"];
type ServerUtilisation = Schema<"Utilisation">;
type ServerSweep = Schema<"Sweep">;

/** Where traffic from outside the stack starts, in the engine's hops. */
export const INTERNET = "internet";

/** The edge id of the traffic clients send to a resource. */
export const entryEdgeId = (target: string): string => `${INTERNET}->${target}:data_flow`;

/** Deepest trace level shown in the "why" panel; deeper nodes are cut. */
const MAX_TRACE_DEPTH = 12;

const DRIVER_LABEL = /^driver ([^\s:]+): /;
const SCALED_DRIVER_LABEL = /^driver (\S+) at scale /;
const ACTION_LABEL = /^action (.+) rate$/;

/** A number from a decimal string, or null. */
function decimal(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** An empty load result, for evaluations the load engine did not run on. */
export function emptyLoad(peakFactor: number): LoadResult {
  return {
    drivers: [],
    actions: {},
    action_drivers: {},
    hops: [],
    peak_factor: peakFactor,
    resources: {},
    edges: {},
    bottlenecks: [],
    division: { drivers: [], actions: [], resources: [], links: [] },
    sweep: null,
    time_profile: null,
    requests: [],
    platforms: [],
  };
}

function benchmarkOf(u: ServerUtilisation): Benchmark | null {
  const c = u.capacity;
  return c ? { id: c.entry_id, label: c.source.title, url: c.source.url ?? null } : null;
}

/** Each benchmark entry id the result uses, with its source, for trace references. */
function benchmarkSources(utils: ServerUtilisation[]): Map<string, Benchmark> {
  const out = new Map<string, Benchmark>();
  for (const u of utils) {
    const b = benchmarkOf(u);
    if (b) out.set(b.id, b);
  }
  return out;
}

/** The derivation under one trace node, as nested nodes. */
export function traceTree(
  trace: ServerTrace,
  id: string,
  sources: ReadonlyMap<string, Benchmark> = new Map(),
  depth = 0,
): TraceNode | null {
  const node = trace[id];
  if (!node) return null;
  const ref = node.ref ?? null;
  const benchmark = ref ? sources.get(ref) : undefined;
  const children =
    depth >= MAX_TRACE_DEPTH
      ? []
      : (node.children ?? [])
          .map((child) => traceTree(trace, child, sources, depth + 1))
          .filter((child): child is TraceNode => child !== null);
  return {
    label: node.label,
    value: node.value,
    unit: node.unit,
    expression: node.expression ?? null,
    source: benchmark
      ? { label: benchmark.label, url: benchmark.url }
      : ref
        ? { label: ref, url: null }
        : null,
    children,
  };
}

/**
 * Driver values as the engine used them: counts as given, rates per second. A rate driver's
 * trace value is per entity of its `per` driver ("100 orders per user per day" is per user),
 * so `per_second` multiplies it by that count to give the total across all entities.
 */
export function driversFromTrace(trace: ServerTrace): DriverValue[] {
  const out: DriverValue[] = [];
  for (const node of Object.values(trace)) {
    const name = DRIVER_LABEL.exec(node.label)?.[1];
    if (!name || node.value === null) continue;
    const rate = node.unit.startsWith("/s");
    const per = rate ? (/^\/s per (.+)$/.exec(node.unit)?.[1] ?? null) : null;
    out.push({
      name,
      kind: rate ? "rate" : "count",
      value: node.value,
      unit: node.unit,
      per,
      every: rate ? "second" : null,
      per_second: rate ? node.value : null,
    });
  }
  const counts = new Map(out.filter((d) => d.kind === "count").map((d) => [d.name, d.value]));
  // A count driver under a scenario scale has a second node with the value the engine used.
  for (const node of Object.values(trace)) {
    const scaled = SCALED_DRIVER_LABEL.exec(node.label)?.[1];
    if (scaled && node.value !== null && counts.has(scaled)) counts.set(scaled, node.value);
  }
  for (const d of out) {
    if (d.kind !== "rate" || d.per === null) continue;
    const entities = counts.get(d.per);
    d.per_second = entities === undefined ? null : d.value * entities;
  }
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

/** Each action's rate in events per second at average load. */
export function actionsFromTrace(trace: ServerTrace): Record<string, number> {
  const out: Record<string, number> = {};
  for (const node of Object.values(trace)) {
    const name = ACTION_LABEL.exec(node.label)?.[1];
    if (name && node.unit === "events/s" && node.value !== null) out[name] = node.value;
  }
  return out;
}

/**
 * The drivers each action's rate reads: the engine adds every driver an action's rate reads
 * as a child of the action's trace node.
 */
export function actionDriversFromTrace(trace: ServerTrace): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const node of Object.values(trace)) {
    const action = ACTION_LABEL.exec(node.label)?.[1];
    if (!action || node.unit !== "events/s") continue;
    const names = new Set<string>();
    for (const child of node.children ?? []) {
      const label = trace[child]?.label ?? "";
      const name = DRIVER_LABEL.exec(label)?.[1] ?? SCALED_DRIVER_LABEL.exec(label)?.[1];
      if (name) names.add(name);
    }
    out[action] = [...names].sort();
  }
  return out;
}

/** Where the traffic goes, hop by hop (`routing.hops`). */
export function hopsOf(load: ServerLoad): LoadHop[] {
  return load.routing.hops.map((h) => ({
    source: h.source,
    target: h.target,
    operation: h.operation,
    unit: h.unit,
    per_second: h.per_s_avg,
    by_action: h.by_action,
  }));
}

function dimensionLoad(
  u: ServerUtilisation,
  trace: ServerTrace,
  sources: ReadonlyMap<string, Benchmark>,
): DimensionLoad {
  const assessable = u.band !== "not_assessable";
  return {
    dimension: u.dimension,
    unit: u.capacity?.unit ?? trace[u.demand.trace_id]?.unit ?? "",
    demand_expected: u.demand.per_s_avg,
    demand_peak: u.demand.per_s_peak,
    capacity: u.capacity?.value ?? null,
    utilisation: assessable ? u.util_peak : null,
    instances: u.instances ?? null,
    at_start: u.util_at_start ?? null,
    benchmark: benchmarkOf(u),
    reason: u.reason ?? null,
    trace: traceTree(trace, u.trace_id ?? u.demand.trace_id, sources),
  };
}

function resourceLoads(load: ServerLoad, sources: ReadonlyMap<string, Benchmark>) {
  const out: Record<string, ResourceLoad> = {};
  for (const u of load.utilisation) {
    const r = (out[u.address] ??= { address: u.address, dimensions: [], peak_utilisation: null });
    const d = dimensionLoad(u, load.trace, sources);
    r.dimensions.push(d);
    if (
      d.utilisation !== null &&
      (r.peak_utilisation === null || d.utilisation > r.peak_utilisation)
    )
      r.peak_utilisation = d.utilisation;
  }
  return out;
}

function isRateMap(value: unknown): value is Record<string, number> {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    Object.values(value).every((v) => typeof v === "number")
  );
}

/**
 * Data flow edges, with the operation rate the target handles. The id follows the graph
 * view's edge ids (`from->to:kind`, then `#n` for repeats).
 */
function edgeLoads(load: ServerLoad): Record<string, EdgeLoad> {
  const out: Record<string, EdgeLoad> = {};
  const seen = new Map<string, number>();
  for (const e of load.routing.edges) {
    const base = `${e.from}->${e.to}:${e.kind}`;
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    const id = n === 0 ? base : `${base}#${String(n)}`;
    const operation = e.attribute ?? "";
    const rates = load.routing.op_rates[`${e.to}|${operation}`];
    const byAction = isRateMap(rates) ? rates : {};
    const ops = Object.values(byAction).reduce((s, v) => s + v, 0);
    out[id] = {
      edge_id: id,
      from: e.from,
      to: e.to,
      operation,
      ops_per_second: ops,
      by_action: byAction,
      monthly_cost: null,
      label: `${count(ops)} ${operation}/s`,
    };
  }
  // Traffic from clients has no graph edge: it enters from outside the stack.
  for (const h of load.routing.hops) {
    if (h.source !== INTERNET || h.unit !== "ops/s") continue;
    const id = entryEdgeId(h.target);
    const seenBefore = out[id];
    const ops = (seenBefore?.ops_per_second ?? 0) + h.per_s_avg;
    const byAction = { ...seenBefore?.by_action };
    for (const [action, n] of Object.entries(h.by_action))
      byAction[action] = (byAction[action] ?? 0) + n;
    out[id] = {
      edge_id: id,
      from: INTERNET,
      to: h.target,
      operation: seenBefore ? "requests" : h.operation,
      ops_per_second: ops,
      by_action: byAction,
      monthly_cost: null,
      label: `${count(ops)} ${seenBefore ? "requests" : h.operation}/s`,
    };
  }
  return out;
}

/** Each action's request, with money as numbers. */
export function requestsOf(load: ServerLoad): RequestPath[] {
  return load.requests.map((r) => ({
    action: r.action,
    per_second: r.per_s_avg,
    inside: r.inside,
    path: r.path,
    at: r.at,
    body_bytes: r.body_bytes,
    reply_bytes: r.reply_bytes,
    handler_ms: r.handler_ms,
    compute_ms: r.compute_ms,
    pulled_bytes: r.pulled_bytes,
    pushed_bytes: r.pushed_bytes,
    path_monthly: decimal(r.path_usd_per_month),
    handler_monthly: decimal(r.handler_usd_per_month),
    monthly: decimal(r.usd_per_month),
    per_million: decimal(r.usd_per_million),
    unpriced: r.unpriced ?? [],
    routes: (r.routes ?? []).map((way) => ({
      path: way.path,
      at: way.at,
      share: way.share,
      per_second: way.per_s_avg,
      rules: way.rules,
      is_copy: way.is_copy,
      standby: way.standby,
      answered: way.answered ?? null,
      missing: way.missing ?? null,
      monthly: decimal(way.usd_per_month),
    })),
    steps: r.steps.map((s) => ({
      kind: s.do,
      label: s.label,
      operation: s.operation,
      target: s.target,
      targets: s.targets,
      share: s.share,
      times: s.times,
      per_second: s.per_s_avg,
      starts_ms: s.starts_ms,
      time_ms: s.time_ms,
      send_bytes: s.send_bytes,
      receive_bytes: s.receive_bytes,
      scan_bytes: s.scan_bytes,
      assumed: s.assumed,
      monthly: decimal(s.usd_per_month),
    })),
  }));
}

function bottlenecks(load: ServerLoad): Bottleneck[] {
  return load.bottlenecks.map((b) => ({
    rank: b.rank,
    address: b.address,
    dimension: b.dimension,
    utilisation: b.util_peak,
    saturation_scale: b.saturation_scale ?? null,
    saturation_driver_value: null,
  }));
}

function division(load: ServerLoad): Division {
  const { actions, resources, ops_per_s: ops, usd_per_month: usd } = load.division;
  const links: DivisionLink[] = [];
  actions.forEach((action, i) => {
    resources.forEach((resource, j) => {
      const rate = ops[i]?.[j] ?? 0;
      if (rate <= 0) return;
      links.push({
        driver: null,
        action,
        resource,
        ops_per_second: rate,
        monthly_cost: decimal(usd?.[i]?.[j]) ?? 0,
      });
    });
  });
  return { drivers: [], actions, resources, links };
}

/** Splits a `"<address>|<dimension>"` key at its last bar. */
function splitPair(key: string): [string, string] {
  const at = key.lastIndexOf("|");
  return at < 0 ? [key, ""] : [key.slice(0, at), key.slice(at + 1)];
}

/** The server's sweep as one series per resource and dimension, against the driver scale. */
export function toSweep(sweep: ServerSweep | null | undefined): Sweep | null {
  if (!sweep || sweep.points.length === 0) return null;
  const keys = [...new Set(sweep.points.flatMap((p) => Object.keys(p.util_peak)))].sort();
  return {
    driver: "driver scale",
    base_value: 1,
    scales: sweep.points.map((p) => p.scale),
    series: keys.map((key) => {
      const [address, dimension] = splitPair(key);
      return {
        address,
        dimension,
        utilisation: sweep.points.map((p) => p.util_peak[key] ?? 0),
      };
    }),
    monthly_cost: sweep.points.map((p) => decimal(p.total_usd)),
    unpriced: sweep.points.map((p) => p.unpriced),
  };
}

/**
 * The load view of an evaluation. Without a load result (no definitions) it is empty, so the
 * load lenses show "not assessable" instead of made-up values.
 */
export function toLoad(
  load: ServerLoad | null | undefined,
  peakFactor: number,
  sweep?: ServerSweep | null,
): LoadResult {
  if (!load) return { ...emptyLoad(peakFactor), sweep: toSweep(sweep) };
  const sources = benchmarkSources(load.utilisation);
  return {
    drivers: driversFromTrace(load.trace),
    actions: actionsFromTrace(load.trace),
    action_drivers: actionDriversFromTrace(load.trace),
    hops: hopsOf(load),
    peak_factor: load.routing.peak_factor,
    resources: resourceLoads(load, sources),
    edges: edgeLoads(load),
    bottlenecks: bottlenecks(load),
    division: division(load),
    sweep: toSweep(sweep),
    requests: requestsOf(load),
    latency: load.latency,
    hop_shares: load.hop_shares,
    balancing: load.balancing,
    platforms: load.platforms.map((p) => ({
      source: p.source,
      target: p.target,
      bytes_per_month: p.bytes_per_month,
      monthly: Number(p.monthly_usd),
      unpriced: p.unpriced,
      paths: p.paths,
    })),
    time_profile: load.time_of_day?.map((p) => ({ hour: p.hour, factor: p.scale })) ?? null,
  };
}
