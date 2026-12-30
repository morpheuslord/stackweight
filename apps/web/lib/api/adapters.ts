/**
 * Turns the server's answers (generated OpenAPI types) into the view shapes the screens use,
 * and scenario edits back into the server's scenario spec. Pure functions, no I/O.
 *
 * Money arrives as decimal strings in USD; the views hold numbers. Load results are mapped
 * in lib/api/load-adapter.ts.
 */
import type {
  ClusterFit,
  AccessMap,
  AttrValue,
  ClassOption,
  ClassSuggestion,
  Comparison,
  Deployment,
  Estimate,
  Evaluation,
  GraphEdge,
  GraphResource,
  GraphView,
  HiddenCost,
  JSONValue,
  LineItem,
  OwnPriceUsed,
  LoadInputs,
  Placement,
  PricingState,
  Resource,
  ResourceCost,
  ScanFiles,
  ScanPlace,
  ScanSummary,
  Scenario,
  ScenarioInput,
  Schema,
  StackKind,
  UnknownItem,
  UnknownsView,
  UnpricedNote,
} from "./types";
import { FREE_ALLOWANCE_COMPONENT, OWN_PRICE_COMPONENT } from "./types";
import { withoutPrice } from "../coverage";
import { dimensionName } from "../dimensions";
import { toLoad } from "./load-adapter";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";

export { emptyLoad, toLoad, toSweep } from "./load-adapter";

type ScanOut = Schema<"ScanOut">;
type ServerGraph = Schema<"GraphView">;
type ServerGroup = Schema<"GroupNode">;
type ServerUnknowns = Schema<"UnknownsView">;
type ScenarioOut = Schema<"ScenarioOut">;
type SpecIn = Schema<"ScenarioSpec-Input">;
type EvaluationOut = Schema<"EvaluationOut">;
type ServerEstimate = Schema<"Estimate">;
type ServerComparison = Schema<"Comparison">;
type ServerResource = Schema<"ResourceView"> | Schema<"Resource-Output">;
type ServerAttr = Schema<"AttrValue-Output">;
type ServerTop = Schema<"TopBottleneckOut">;
type ServerClassOption = Schema<"ClassOption">;
type ServerClassSuggestion = Schema<"ClassSuggestion">;

/** A number from a decimal string, or null. */
export function num(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

const UNKNOWN_ATTR: AttrValue = { value: null, source: "unknown", reason: null, origin: null };

function attr(a: ServerAttr | undefined): AttrValue {
  if (!a) return UNKNOWN_ATTR;
  return {
    value: a.value as JSONValue,
    source: a.source,
    reason: a.reason ?? null,
    origin: a.origin ? { file: a.origin.file, line: a.origin.line ?? 0 } : null,
  };
}

function placement(p: ServerResource["placement"]): Placement {
  return {
    region: attr(p?.region),
    zone: attr(p?.zone),
    network_id: attr(p?.network_id),
    subnet_id: attr(p?.subnet_id),
  };
}

function stackKind(value: string | null | undefined): StackKind {
  return value && value in STACK_KIND_LABELS ? (value as StackKind) : "terraform";
}

/**
 * Scan list rows, newest first, numbered as the server numbers them (numbers stay when
 * other scans are deleted). Cost and bottleneck readouts need an evaluation and stay empty.
 */
export function toScans(list: ScanOut[]): ScanSummary[] {
  return [...list]
    .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.number - a.number)
    .map((s) => toScan(s));
}

/** Where a bottleneck saturates: "2.1× load" from its saturation scale, else its dimension. */
export function saturationText(top: ServerTop): string {
  const scale = top.saturation_scale;
  if (typeof scale === "number" && Number.isFinite(scale) && scale > 0) {
    const shown = scale >= 10 ? Math.round(scale) : Math.round(scale * 100) / 100;
    return `${String(shown)}× load`;
  }
  return top.dimension ? dimensionName(top.dimension) : "peak load";
}

/** What stands for the branch of a scan whose branch was deleted. */
export const GONE_BRANCH = "deleted branch";

/** Where a scan sits in the history. */
export function toPlace(s: ScanOut): ScanPlace {
  const c = s.counts;
  return {
    short_id: s.short_id ?? "",
    message: s.message ?? null,
    branch: s.branch ?? GONE_BRANCH,
    parents: s.parents,
    tags: s.tags,
    live: s.live,
    author:
      s.author ??
      (s.source === "agent" ? { name: "Agent", kind: "agent" } : { name: "Upload", kind: "user" }),
    deployments: s.deployments.map(toDeployment),
    holds_users: s.holds_users ?? null,
    needs_users: s.needs_users ?? null,
    // The counts of changes are empty until the scan is compared with the one before it.
    counts:
      c.added === null || c.added === undefined
        ? null
        : {
            added: c.added,
            changed: c.changed ?? 0,
            removed: c.removed ?? 0,
            resources: c.resources,
          },
    base_framework: s.base_framework ?? null,
  };
}

export function toDeployment(d: Partial<Deployment> & { name: string }): Deployment {
  return {
    name: d.name,
    root: d.root ?? "",
    framework: d.framework ?? "terraform",
    providers: d.providers ?? [],
    platform: d.platform ?? null,
    role: d.role ?? "live",
    copy_of: d.copy_of ?? null,
    kept_from: d.kept_from ?? null,
  };
}

export function toScan(s: ScanOut, number: number = s.number): ScanSummary {
  const summary = s.summary ?? null;
  const top = summary?.top_bottleneck ?? null;
  const place = toPlace(s);
  return {
    id: s.id,
    number,
    name: s.name,
    label: s.name ?? `Scan #${String(number)}`,
    parent_id: s.parent_scan_id,
    created_by_user_id: s.created_by_user_id,
    source: s.source,
    status: s.status,
    stack_kind: stackKind(s.stack_kind),
    resource_count: s.stats.resources ?? null,
    // Where no estimate comes along, such as for a branch: as it was worked out for the scan.
    monthly: num(summary ? summary.monthly_usd : (s.total_usd ?? null)),
    unpriced: summary ? summary.unpriced : s.unpriced,
    coverage: summary?.coverage_score ?? null,
    first_bottleneck: top
      ? { label: top.address, at: saturationText(top), util: top.util_peak }
      : null,
    error: s.error,
    environment: s.environment ?? null,
    ...place,
    created_at: s.created_at,
    created_by: place.author.name,
  };
}

/** A scan's files as the server lists them. */
export function toScanFiles(f: Schema<"ScanFilesOut">): ScanFiles {
  return {
    available: f.available,
    reason: f.unavailable_reason ?? null,
    keeps_uploads: f.keeps_uploads,
    editable_limit: f.editable_limit_bytes,
    files: f.files.map((x) => ({ path: x.path, size: x.size, editable: x.editable })),
  };
}

function toClassOption(o: ServerClassOption): ClassOption {
  return {
    instance_class: o.instance_class,
    capacity: o.capacity,
    util_peak: o.util_peak,
    band: o.band,
    meets_target: o.meets_target,
    benchmark_id: o.benchmark_id ?? null,
    monthly: num(o.monthly_usd),
    delta: num(o.delta_usd),
    reason: o.reason ?? null,
  };
}

/** The server's class suggestion, with money as numbers and unknowns kept as null. */
export function toClassSuggestion(s: ServerClassSuggestion): ClassSuggestion {
  return {
    address: s.address,
    attribute: s.attribute ?? null,
    current_class: s.current_class ?? null,
    dimension: s.dimension ?? null,
    unit: s.unit ?? null,
    demand_peak: s.demand_peak ?? null,
    current_capacity: s.current_capacity ?? null,
    current_util_peak: s.current_util_peak ?? null,
    current_monthly: num(s.current_monthly_usd),
    target: s.target,
    suggested: s.suggested ? toClassOption(s.suggested) : null,
    options: s.options.map(toClassOption),
    reason: s.reason ?? null,
  };
}

export function toResource(r: ServerResource): Resource {
  return {
    address: r.address,
    provider: r.provider,
    type: r.type,
    name: r.name,
    mode: r.mode,
    attributes: Object.fromEntries(Object.entries(r.attributes).map(([k, v]) => [k, attr(v)])),
    placement: placement(r.placement),
    conditional: r.conditional,
    source_ref: r.source_ref ? { file: r.source_ref.file, line: r.source_ref.line ?? 0 } : null,
  };
}

function labelOf(address: string, name: string): string {
  const tail = address.split(".").at(-1) ?? address;
  return tail.includes("[") ? tail : name;
}

function walk(groups: ServerGroup[], out: Record<string, string>): void {
  for (const g of groups) {
    out[g.id] = g.label;
    const last = g.id.split(/[/:]/).at(-1);
    if (last) out[last] = g.label;
    walk(g.children, out);
  }
}

export function toGraph(
  scanId: string,
  g: ServerGraph,
  access: AccessMap | null = null,
): GraphView {
  const resources: GraphResource[] = g.resources.map((r) => ({
    ...toResource(r),
    label: labelOf(r.address, r.name),
    derived: r.derived_from ? { parent: r.derived_from, rule_id: "" } : null,
    free: r.state === "free",
    security_groups: r.security_groups ?? [],
  }));
  const zone = new Map(resources.map((r) => [r.address, r.placement.zone.value]));
  const seen = new Map<string, number>();
  const edges: GraphEdge[] = g.edges.map((e) => {
    const base = `${e.from}->${e.to}:${e.kind}`;
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    const a = zone.get(e.from);
    const b = zone.get(e.to);
    return {
      id: n === 0 ? base : `${base}#${String(n)}`,
      from: e.from,
      to: e.to,
      kind: e.kind,
      attribute: e.attribute ?? null,
      billable: null,
      crosses_zone: typeof a === "string" && typeof b === "string" && a !== b,
    };
  });
  const labels: Record<string, string> = {};
  walk(g.groups, labels);
  return {
    scan_id: scanId,
    resources,
    edges,
    security_groups: Object.entries(g.security_group_hulls).map(([address, members]) => ({
      address,
      label: address.split(".").at(-1) ?? address,
      members,
    })),
    externals: [],
    labels,
    access,
  };
}

/** What a value has to be for the engine to use it: a number is no text to it. */
function fillKind(attribute: string | null): "text" | "number" | "count" {
  if (!attribute) return "text";
  if (/(^|_)(count|nodes|control_planes)$/.test(attribute)) return "count";
  return /_(cpu|gib|gb|usd)$/.test(attribute) ? "number" : "text";
}

export function toUnknowns(scanId: string, u: ServerUnknowns): UnknownsView {
  const items: UnknownItem[] = u.unknowns.map((r, i) => {
    const target = r.variable
      ? `var.${r.variable}`
      : [r.address, r.attribute].filter(Boolean).join(".");
    const readBy = r.read_by ?? null;
    const asked = readBy !== null && r.fillable;
    return {
      id: `u${String(i)}`,
      group: readBy === null ? "other" : r.variable ? "variable" : "attribute",
      address: r.address,
      attribute: r.attribute,
      variable: r.variable ?? null,
      readers: r.readers ?? [],
      read_by: readBy,
      title: target || "Unresolved value",
      detail: r.reason,
      fill: asked
        ? { label: r.variable ?? r.attribute ?? "Value", unit: null, kind: fillKind(r.attribute) }
        : null,
      rescan_hint: null,
    };
  });
  const seen = new Set<string>();
  const notes: UnknownItem[] = [];
  for (const [i, w] of u.warnings.entries()) {
    if (seen.has(w.message)) continue;
    seen.add(w.message);
    notes.push({
      id: `w${String(i)}`,
      group: "note",
      address: null,
      attribute: null,
      variable: null,
      readers: [],
      read_by: null,
      title: w.code.replaceAll("_", " "),
      detail: w.message,
      fill: null,
      rescan_hint: w.origin
        ? `${w.origin.file}${w.origin.line ? `:${String(w.origin.line)}` : ""}`
        : null,
    });
  }
  return { scan_id: scanId, items: [...items, ...notes] };
}

/* ---------- Scenarios ---------- */

function loadInputs(spec: ScenarioOut["spec"]): LoadInputs {
  const raw = spec.load_inputs;
  return {
    drivers: { ...(raw?.driver_values ?? {}) },
    peak_factor: raw?.peak_factor ?? null,
    scale: raw?.scale ?? 1,
    definition_set_version_id: spec.definition_set_version_id ?? null,
    time_profile: raw?.time_profile ? [...raw.time_profile] : null,
    load_profile: raw?.load_profile ?? null,
  };
}

export function toScenario(s: ScenarioOut): Scenario {
  const spec = s.spec;
  return {
    id: s.id,
    scan_id: s.scan_id,
    name: s.name,
    is_baseline: s.is_baseline,
    version: String(s.version),
    overrides: spec.overrides ?? {},
    toggles: spec.toggles ?? {},
    added_resources: (spec.added_resources ?? []).map(toResource),
    unknown_fills: {
      attributes: spec.attribute_fills ?? {},
      variables: spec.variable_fills ?? {},
    },
    usage: spec.usage ?? {},
    load_inputs: loadInputs(spec),
    pricing_adjustments: spec.pricing ?? null,
  };
}

/** The server's scenario spec for an edited scenario. */
export function toSpec(input: ScenarioInput): SpecIn {
  const { drivers, peak_factor, scale, time_profile, load_profile } = input.load_inputs;
  return {
    overrides: input.overrides,
    toggles: input.toggles,
    added_resources: input.added_resources,
    attribute_fills: input.unknown_fills.attributes,
    variable_fills: input.unknown_fills.variables,
    ...(input.usage && Object.keys(input.usage).length > 0 ? { usage: input.usage } : {}),
    load_inputs: {
      driver_values: drivers,
      peak_factor,
      scale,
      time_profile,
      // Only what was set is sent; the server knows the rest.
      ...(load_profile ? { load_profile: load_profile as Schema<"LoadProfileDef-Input"> } : {}),
    },
    pricing: (input.pricing_adjustments ?? null) as SpecIn["pricing"],
    definition_set_version_id: input.load_inputs.definition_set_version_id,
  };
}

/* ---------- Evaluation ---------- */

const STATES: readonly PricingState[] = [
  "priced",
  "priced_with_assumptions",
  "free",
  "excluded",
  "unpriced",
];

function toLineItem(
  li: ServerEstimate["line_items"][number],
  e: ServerEstimate,
  why: Map<string, string>,
  titles: Record<string, string>,
): LineItem {
  return {
    address: li.address,
    component_id: li.component_id,
    description:
      li.label ??
      (li.category === "hidden" ? titles[li.rule_id ?? ""] : undefined) ??
      (li.component_id === OWN_PRICE_COMPONENT
        ? "Whole resource"
        : li.component_id.replaceAll("_", " ")),
    quantity: num(li.quantity),
    unit: li.unit,
    unit_price: num(li.unit_price_usd),
    monthly: num(li.monthly_usd),
    category: li.category,
    sku: li.price_skus[0] ?? null,
    snapshot_id: li.snapshot_id ?? null,
    sources: li.input_sources,
    rule_id: li.rule_id ?? null,
    state: li.priced ? (e.resource_states[li.address] ?? "priced") : "unpriced",
    reason: li.reason ?? null,
    why: li.priced ? null : (why.get(noteKey(li.address, li.component_id)) ?? null),
    label: li.label ?? null,
    worked_out: li.worked_out
      ? {
          low: num(li.worked_out.low_usd) ?? 0,
          high: num(li.worked_out.high_usd) ?? 0,
          figures: li.worked_out.figures,
        }
      : null,
    tier_pool: li.tier_pool
      ? { quantity: num(li.tier_pool.quantity) ?? 0, lines: li.tier_pool.lines }
      : null,
    own_price: (li as { own_price?: OwnPriceUsed | null }).own_price ?? null,
    flow_target: li.flow?.target ?? null,
  };
}

const noteKey = (address: string, component: string | null) => `${address}\u0000${component ?? ""}`;

function toCluster(c: Schema<"ClusterFit">): ClusterFit {
  return {
    address: c.address,
    service: c.service,
    cloud: c.cloud,
    pools: c.pools.map((p) => ({
      address: p.address,
      machine: p.machine ?? null,
      nodes: p.nodes ?? null,
      fewest: p.nodes_lowest ?? null,
      most: p.nodes_highest ?? null,
      limit: p.limit ?? null,
      cpu_share: p.cpu_share ?? null,
      memory_share: p.memory_share ?? null,
      monthly: num(p.monthly_usd),
      reason: p.reason ?? null,
    })),
    workloads: c.workloads.map((w) => ({
      address: w.address,
      pods: w.pods,
      cpu: w.cpu,
      memory_gib: w.memory_gib,
      monthly: num(w.monthly_usd),
      note: w.note ?? null,
    })),
    unused_monthly: num(c.unused_usd),
    waiting: c.waiting,
    notes: c.notes,
  };
}

/**
 * The costs that the code does not name, one line for each rule, the largest first. The engine has a
 * line for every resource and every way its data goes. What is taken off is no cost.
 */
function hiddenCosts(items: LineItem[]): HiddenCost[] {
  const rules = new Map<string, LineItem[]>();
  for (const li of items) {
    if (li.category !== "hidden" || li.component_id === FREE_ALLOWANCE_COMPONENT) continue;
    const rule = li.rule_id ?? li.component_id;
    rules.set(rule, [...(rules.get(rule) ?? []), li]);
  }
  return [...rules.entries()]
    .map(([rule, lines]) => {
      const priced = lines.filter((li) => li.monthly !== null);
      const on = [...new Set(lines.map((li) => li.address))];
      const missing = priced.length > 0 && priced.length < lines.length;
      const where = on.length === 1 ? `on ${on[0] ?? ""}` : `on ${String(on.length)} resources`;
      return {
        rule_id: rule,
        title: lines[0]?.description ?? rule,
        detail: missing ? `${where}, a part of it without a price` : where,
        monthly: priced.length ? priced.reduce((s, li) => s + (li.monthly ?? 0), 0) : null,
        included_in: null,
      };
    })
    .sort((a, b) => (b.monthly ?? -1) - (a.monthly ?? -1) || a.title.localeCompare(b.title));
}

export function toEstimate(
  e: ServerEstimate,
  notes: UnpricedNote[] = [],
  titles: Record<string, string> = {},
): Estimate {
  const why = new Map(notes.map((n) => [noteKey(n.address, n.component_id), n.message]));
  const lineItems = e.line_items.map((li) => toLineItem(li, e, why, titles));
  const monthlyBy = new Map<string, number>();
  for (const li of lineItems) {
    monthlyBy.set(li.address, (monthlyBy.get(li.address) ?? 0) + (li.monthly ?? 0));
  }
  const resources: Record<string, ResourceCost> = {};
  for (const [address, state] of Object.entries(e.resource_states)) {
    resources[address] = {
      state,
      monthly: monthlyBy.get(address) ?? 0,
      reason: e.resource_reasons[address] ?? null,
    };
  }
  const total = num(e.totals.total_usd) ?? 0;
  const range = Array.isArray(e.range_usd) ? e.range_usd.map((v) => num(v)) : [];
  const counts = Object.fromEntries(STATES.map((s) => [s, e.coverage.counts[s] ?? 0])) as Record<
    PricingState,
    number
  >;
  return {
    currency: "USD",
    total_monthly: total,
    range: { low: range[0] ?? total, high: range[1] ?? total },
    display: e.display
      ? {
          code: e.display.code,
          total: num(e.display.total) ?? 0,
          rate: e.display.usd_rate,
          note: e.display.note,
        }
      : null,
    worked_out: e.worked_out
      ? {
          total: num(e.worked_out.usd) ?? 0,
          low: num(e.worked_out.low_usd) ?? 0,
          high: num(e.worked_out.high_usd) ?? 0,
        }
      : null,
    totals_by_provider: Object.fromEntries(
      Object.entries(e.totals.by_provider).map(([k, v]) => [k, num(v) ?? 0]),
    ),
    resources,
    line_items: lineItems,
    coverage: {
      ...counts,
      total: STATES.reduce((n, s) => n + counts[s], 0),
      score: e.coverage.score,
      partly_priced: e.coverage.partly_priced,
      charges_without_price: e.coverage.charges_without_price,
      left_out: e.coverage.left_out,
    },
    hidden: hiddenCosts(lineItems),
    unpriced_notes: notes,
    alternatives: e.alternatives.map((a) => ({
      id: a.id,
      address: a.address,
      title: a.title,
      monthly: num(a.monthly_usd) ?? 0,
      replaces: num(a.replaces_usd) ?? 0,
      saving: num(a.saving_usd) ?? 0,
      explanation: a.explanation,
      reference: a.reference,
    })),
    month: e.month,
    viewers: e.viewers ?? null,
    clusters: (e.clusters ?? []).map(toCluster),
  };
}

export function toEvaluation(
  out: EvaluationOut,
  scenarioId: string,
  peakFactor: number,
  computedAt: string = new Date().toISOString(),
): Evaluation {
  return {
    id: out.evaluation_id ?? out.input_hash,
    scenario_id: scenarioId,
    computed_at: computedAt,
    duration_ms: out.duration_ms,
    sweep_status: sweepStatus(out.sweep_status, out.sweep !== null),
    estimate: toEstimate(out.estimate, out.unpriced, out.rule_titles),
    load: toLoad(out.load, peakFactor, out.sweep),
    access: out.access,
    timeline: out.timeline ?? null,
    scaling: out.scaling,
  };
}

function sweepStatus(status: string | undefined, has: boolean): Evaluation["sweep_status"] {
  if (has) return "done";
  if (status === "pending" || status === "unavailable" || status === "not_requested") {
    return status;
  }
  // "ready" without a sweep, or no status at all: there is nothing more to wait for.
  return "done";
}

/* ---------- Compare ---------- */

/** The server's comparison of two saved scenarios. */
export function toComparison(
  c: ServerComparison,
  names: { base: string; other: string },
): Comparison {
  return {
    base: {
      scenario_id: c.base_scenario_id,
      name: names.base,
      total_monthly: num(c.total.base_usd) ?? 0,
      unpriced: c.base_unpriced,
    },
    other: {
      scenario_id: c.other_scenario_id,
      name: names.other,
      total_monthly: num(c.total.other_usd) ?? 0,
      unpriced: c.other_unpriced,
    },
    resources: c.by_resource.map((d) => ({
      address: d.key,
      cost_delta: num(d.delta_usd) ?? 0,
      utilisation_delta: null,
    })),
  };
}

/** A comparison of two evaluations, for scenarios with edits the server has not stored. */
export function diffEvaluations(
  a: Evaluation,
  b: Evaluation,
  names: { base: string; other: string },
): Comparison {
  const addresses = new Set([
    ...Object.keys(a.estimate.resources),
    ...Object.keys(b.estimate.resources),
    ...Object.keys(a.load.resources),
    ...Object.keys(b.load.resources),
  ]);
  const resources = [...addresses]
    .map((address) => {
      const ua = a.load.resources[address]?.peak_utilisation ?? null;
      const ub = b.load.resources[address]?.peak_utilisation ?? null;
      return {
        address,
        cost_delta:
          (b.estimate.resources[address]?.monthly ?? 0) -
          (a.estimate.resources[address]?.monthly ?? 0),
        utilisation_delta: ua !== null && ub !== null ? ub - ua : null,
      };
    })
    .filter((d) => d.cost_delta !== 0 || (d.utilisation_delta ?? 0) !== 0)
    .sort((x, y) => Math.abs(y.cost_delta) - Math.abs(x.cost_delta));
  return {
    base: {
      scenario_id: a.scenario_id,
      name: names.base,
      total_monthly: a.estimate.total_monthly,
      unpriced: withoutPrice(a.estimate.coverage),
    },
    other: {
      scenario_id: b.scenario_id,
      name: names.other,
      total_monthly: b.estimate.total_monthly,
      unpriced: withoutPrice(b.estimate.coverage),
    },
    resources,
  };
}
