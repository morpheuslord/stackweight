/**
 * Turns the server's answers (generated OpenAPI types) into the view shapes the screens use,
 * and scenario edits back into the server's scenario spec. Pure functions, no I/O.
 *
 * Money arrives as decimal strings in USD; the views hold numbers. Load results are passed
 * through when the server sends them and are empty otherwise, so the load lenses show
 * "not assessable" instead of made-up values.
 */
import type {
  AttrValue,
  Comparison,
  Estimate,
  Evaluation,
  GraphEdge,
  GraphResource,
  GraphView,
  HiddenCost,
  JSONValue,
  LineItem,
  LoadInputs,
  LoadResult,
  Placement,
  PricingState,
  Resource,
  ResourceCost,
  ScanSummary,
  Scenario,
  ScenarioInput,
  Schema,
  StackKind,
  UnknownItem,
  UnknownsView,
} from "./types";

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
  return value === "ansible" || value === "mixed" ? value : "terraform";
}

/**
 * Scan list rows. The server has no scan number, so scans are numbered by age within the
 * project (the oldest is 1). Cost and bottleneck readouts need an evaluation and stay empty.
 */
export function toScans(list: ScanOut[]): ScanSummary[] {
  const byAge = [...list].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const numbers = new Map(byAge.map((s, i) => [s.id, i + 1]));
  return [...list]
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .map((s) => toScan(s, numbers.get(s.id) ?? 0));
}

export function toScan(s: ScanOut, number: number): ScanSummary {
  return {
    id: s.id,
    number,
    source: s.source,
    status: s.status,
    stack_kind: stackKind(s.stack_kind),
    resource_count: s.stats.resources ?? null,
    monthly: null,
    coverage: null,
    first_bottleneck: null,
    error: s.error,
    created_at: s.created_at,
    created_by: s.source === "agent" ? "Agent" : "Upload",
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

export function toGraph(scanId: string, g: ServerGraph): GraphView {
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
  };
}

export function toUnknowns(scanId: string, u: ServerUnknowns): UnknownsView {
  const items: UnknownItem[] = u.unknowns.map((r, i) => {
    const target = r.variable
      ? `var.${r.variable}`
      : [r.address, r.attribute].filter(Boolean).join(".");
    return {
      id: `u${String(i)}`,
      group: r.variable ? "variable_without_value" : "assumption",
      address: r.address,
      attribute: r.attribute,
      variable: r.variable ?? null,
      depends_on_vars: r.depends_on_vars ?? [],
      title: target || "Unresolved value",
      detail: r.reason,
      fill: r.fillable
        ? { label: r.variable ?? r.attribute ?? "Value", unit: null, kind: "text" }
        : null,
      rescan_hint: r.fillable ? null : "Set this value in the stack and scan again.",
    };
  });
  const warnings: UnknownItem[] = u.warnings.map((w, i) => ({
    id: `w${String(i)}`,
    group: "not_priced",
    address: null,
    attribute: null,
    variable: null,
    depends_on_vars: [],
    title: w.code.replaceAll("_", " "),
    detail: w.message,
    fill: null,
    rescan_hint: w.origin
      ? `${w.origin.file}${w.origin.line ? `:${String(w.origin.line)}` : ""}`
      : null,
  }));
  return { scan_id: scanId, items: [...items, ...warnings] };
}

/* ---------- Scenarios ---------- */

function loadInputs(spec: ScenarioOut["spec"]): LoadInputs {
  const raw = spec.load_inputs ?? {};
  const drivers: Record<string, number> = {};
  const rawDrivers: unknown = raw.drivers;
  if (rawDrivers && typeof rawDrivers === "object" && !Array.isArray(rawDrivers)) {
    for (const [k, v] of Object.entries(rawDrivers as Record<string, unknown>)) {
      if (typeof v === "number") drivers[k] = v;
    }
  }
  return {
    drivers,
    peak_factor: typeof raw.peak_factor === "number" ? raw.peak_factor : 1,
    definition_set_version_id: spec.definition_set_version_id ?? null,
    time_profile: typeof raw.time_profile === "string" ? raw.time_profile : null,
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
    load_inputs: loadInputs(spec),
    pricing_adjustments: spec.pricing ?? null,
  };
}

/** The server's scenario spec for an edited scenario. */
export function toSpec(input: ScenarioInput): SpecIn {
  const load: Record<string, JSONValue> = {
    drivers: input.load_inputs.drivers,
    peak_factor: input.load_inputs.peak_factor,
  };
  if (input.load_inputs.time_profile) load.time_profile = input.load_inputs.time_profile;
  return {
    overrides: input.overrides,
    toggles: input.toggles,
    added_resources: input.added_resources,
    attribute_fills: input.unknown_fills.attributes,
    variable_fills: input.unknown_fills.variables,
    load_inputs: load,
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

function toLineItem(li: ServerEstimate["line_items"][number], e: ServerEstimate): LineItem {
  return {
    address: li.address,
    component_id: li.component_id,
    description: li.component_id.replaceAll("_", " "),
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
  };
}

export function toEstimate(e: ServerEstimate): Estimate {
  const lineItems = e.line_items.map((li) => toLineItem(li, e));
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
  const hidden: HiddenCost[] = lineItems
    .filter((li) => li.category === "hidden")
    .map((li) => ({
      rule_id: li.rule_id ?? li.component_id,
      title: li.description,
      detail: li.reason ?? `On ${li.address}`,
      monthly: li.monthly,
      included_in: null,
    }));
  return {
    currency: "USD",
    total_monthly: total,
    range: { low: range[0] ?? total, high: range[1] ?? total },
    totals_by_provider: Object.fromEntries(
      Object.entries(e.totals.by_provider).map(([k, v]) => [k, num(v) ?? 0]),
    ),
    resources,
    line_items: lineItems,
    coverage: {
      ...counts,
      total: STATES.reduce((n, s) => n + counts[s], 0),
      score: e.coverage.score,
    },
    hidden,
  };
}

/** An empty load result, for evaluations the load engine did not run on. */
export function emptyLoad(peakFactor: number): LoadResult {
  return {
    drivers: [],
    actions: {},
    peak_factor: peakFactor,
    resources: {},
    edges: {},
    bottlenecks: [],
    division: { drivers: [], actions: [], resources: [], links: [] },
    sweep: null,
    time_profile: null,
  };
}

/**
 * The server's load result when it already has the view's shape, otherwise an empty one.
 * Missing fields fall back to empty values so a partial result never breaks a lens.
 */
export function toLoad(load: EvaluationOut["load"], peakFactor: number): LoadResult {
  const empty = emptyLoad(peakFactor);
  if (!load || typeof load !== "object") return empty;
  const l = load as Partial<LoadResult>;
  if (!l.resources || typeof l.resources !== "object" || !Array.isArray(l.bottlenecks))
    return empty;
  return {
    drivers: Array.isArray(l.drivers) ? l.drivers : empty.drivers,
    actions: l.actions ?? empty.actions,
    peak_factor: typeof l.peak_factor === "number" ? l.peak_factor : peakFactor,
    resources: l.resources,
    edges: l.edges ?? empty.edges,
    bottlenecks: l.bottlenecks,
    division: l.division ?? empty.division,
    sweep: l.sweep ?? null,
    time_profile: l.time_profile ?? null,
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
    sweep_status: out.sweep_status === "pending" ? "pending" : "done",
    estimate: toEstimate(out.estimate),
    load: toLoad(out.load, peakFactor),
  };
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
    },
    other: {
      scenario_id: c.other_scenario_id,
      name: names.other,
      total_monthly: num(c.total.other_usd) ?? 0,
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
    base: { scenario_id: a.scenario_id, name: names.base, total_monthly: a.estimate.total_monthly },
    other: {
      scenario_id: b.scenario_id,
      name: names.other,
      total_monthly: b.estimate.total_monthly,
    },
    resources,
  };
}
