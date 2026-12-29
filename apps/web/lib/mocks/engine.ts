/**
 * MOCK EVALUATOR. Stands in for POST /scans/{id}/evaluate while the server is not wired:
 * it scales the fixture amounts in ./catalog linearly with the drivers so the workspace
 * responds to edits. It is not the load or estimate engine and is only reachable when
 * NEXT_PUBLIC_STACKWEIGHT_MOCK=1.
 */
import type {
  Bottleneck,
  Comparison,
  DimensionLoad,
  Division,
  EdgeLoad,
  Evaluation,
  LoadHop,
  GraphView,
  HiddenCost,
  LineItem,
  PricingAlternative,
  PricingState,
  ResourceCost,
  ResourceLoad,
  ScenarioInput,
  Sweep,
  TraceNode,
  UnpricedNote,
} from "../api/types";
import { FREE_ALLOWANCE_COMPONENT } from "../api/types";
import {
  ACTIONS,
  ACTION_DRIVER,
  ASSUMED,
  BASE_DRIVERS,
  CLASS_ATTRIBUTE,
  CLASS_CAPACITY,
  CLASS_PRICE,
  COST_SPECS,
  EDGE_SPECS,
  LOAD_SPECS,
  type Action,
  type PerEvent,
} from "./catalog";
import { MOCK_ACCESS_CHECKS } from "./access-map";
import { requestsMock } from "./requests";
import { MOCK_SNAPSHOTS, mockLineSku } from "./prices";

type Rates = Record<Action, number>;

/** What the mock's 5 GB of free log ingestion is worth, at 0.5 USD per GB. */
const MOCK_FREE_LOGS_USD = 2.5;

function amount(rates: Rates, per: PerEvent): number {
  return ACTIONS.reduce((s, a) => s + rates[a] * (per[a] ?? 0), 0);
}

function rateTrace(
  rates: Rates,
  per: PerEvent,
  split: number,
  drivers: Record<string, number>,
): TraceNode[] {
  return ACTIONS.filter((a) => per[a]).map((a) => ({
    label: a,
    value: (rates[a] * (per[a] ?? 0)) / split,
    unit: "/s",
    expression: `${fmt(rates[a])}/s × ${per[a] ?? 0}${split > 1 ? ` ÷ ${split}` : ""}`,
    source: null,
    children: [
      {
        label: ACTION_DRIVER[a],
        value: drivers[ACTION_DRIVER[a]] ?? 0,
        unit: "per user per second",
        expression: null,
        source: null,
        children: [],
      },
      {
        label: "users",
        value: drivers.users ?? 0,
        unit: "users",
        expression: null,
        source: null,
        children: [],
      },
    ],
  }));
}

const fmt = (n: number): string => (Math.round(n * 100) / 100).toLocaleString("en-US");

export function evaluateMock(
  input: ScenarioInput,
  scenarioId: string,
  graph: GraphView,
): Evaluation {
  const drivers = { ...BASE_DRIVERS, ...input.load_inputs.drivers };
  // Without a scenario value, the mock definition set's peak_factor driver (2) applies.
  const pf = input.load_inputs.peak_factor ?? input.load_inputs.drivers.peak_factor ?? 2;
  const users = drivers.users;
  const rates: Rates = {
    send_message: users * drivers.messages_per_user,
    upload_image: users * drivers.images_per_user * 0.5,
    view_image: users * drivers.images_per_user * 0.5,
  };
  const byAddress = new Map(graph.resources.map((r) => [r.address, r]));
  const excluded = new Set<string>();
  for (const r of graph.resources) {
    const parent = r.derived?.parent;
    if (input.toggles[r.address] === false || (parent && input.toggles[parent] === false))
      excluded.add(r.address);
  }

  const classOf = (address: string): string | null => {
    const r = byAddress.get(address);
    if (!r) return null;
    const owner = r.derived?.parent ?? address;
    const attr = CLASS_ATTRIBUTE[r.type];
    if (!attr) return null;
    const o = input.overrides[owner]?.[attr];
    if (typeof o === "string") return o;
    const base = byAddress.get(owner)?.attributes[attr]?.value;
    return typeof base === "string" ? base : null;
  };

  // Load per resource and dimension.
  const resources: Record<string, ResourceLoad> = {};
  for (const [address, dims] of Object.entries(LOAD_SPECS)) {
    if (excluded.has(address)) continue;
    const cls = classOf(address);
    const out: DimensionLoad[] = dims.map((d) => {
      const expected = amount(rates, d.per_event) / d.split;
      const peak = expected * pf;
      let capacity: number | null = null;
      let benchmark = null;
      let reason: string | null = null;
      if ("byClass" in d.capacity) {
        const entry = cls ? CLASS_CAPACITY[cls]?.[d.capacity.byClass] : undefined;
        capacity = entry?.capacity ?? null;
        benchmark = entry?.benchmark ?? null;
        reason = entry ? null : `No benchmark for ${cls ?? "this class"}`;
      } else {
        capacity = d.capacity.fixed;
        benchmark = d.capacity.benchmark ?? null;
        reason = d.capacity.reason ?? null;
      }
      const utilisation = capacity ? peak / capacity : null;
      const trace: TraceNode = {
        label: `${d.dimension} at peak`,
        value: peak,
        unit: d.unit,
        expression: `avg × peak ${pf}`,
        source: null,
        children: [
          {
            label: `avg ${d.dimension}`,
            value: expected,
            unit: d.unit,
            expression: d.expression,
            source: null,
            children: rateTrace(rates, d.per_event, d.split, drivers),
          },
          ...(capacity !== null
            ? [
                {
                  label: "capacity",
                  value: capacity,
                  unit: d.unit,
                  expression: null,
                  source: benchmark ? { label: benchmark.label, url: benchmark.url } : null,
                  children: [],
                },
              ]
            : []),
        ],
      };
      return {
        dimension: d.dimension,
        unit: d.unit,
        demand_expected: expected,
        demand_peak: peak,
        capacity,
        utilisation,
        benchmark,
        reason,
        trace,
      };
    });
    const assessable = out.map((d) => d.utilisation).filter((u): u is number => u !== null);
    resources[address] = {
      address,
      dimensions: out,
      peak_utilisation: assessable.length ? Math.max(...assessable) : null,
    };
  }

  // Edges.
  const edges: Record<string, EdgeLoad> = {};
  for (const edge of graph.edges) {
    const spec = EDGE_SPECS[edge.id];
    if (!spec || excluded.has(edge.from) || excluded.has(edge.to)) continue;
    const ops = amount(rates, spec.per_event) / spec.split;
    const base =
      amount({ send_message: 1000, upload_image: 500, view_image: 500 }, spec.per_event) /
      spec.split;
    const by_action: Record<string, number> = {};
    for (const a of ACTIONS)
      if (spec.per_event[a]) by_action[a] = (rates[a] * (spec.per_event[a] ?? 0)) / spec.split;
    edges[edge.id] = {
      edge_id: edge.id,
      from: edge.from,
      to: edge.to,
      operation: spec.operation,
      ops_per_second: ops,
      by_action,
      monthly_cost: spec.cost === null ? null : base > 0 ? (spec.cost * ops) / base : 0,
      label: `${fmt(ops)} ${spec.operation}/s`,
    };
  }

  const hops = hopsMock(edges);
  const estimate = estimateMock(input, graph, rates, excluded, classOf);
  const bottlenecks = rankBottlenecks(resources, users);
  return {
    id: `eval_${scenarioId}_${Math.round(users)}_${pf}`,
    scenario_id: scenarioId,
    computed_at: new Date(0).toISOString(),
    duration_ms: 42,
    sweep_status: "done",
    estimate,
    load: {
      drivers: [
        {
          name: "users",
          kind: "count",
          value: users,
          unit: "users",
          per: null,
          every: null,
          per_second: null,
        },
        {
          name: "messages_per_user",
          kind: "rate",
          value: drivers.messages_per_user,
          unit: "messages",
          per: "users",
          every: "second",
          per_second: rates.send_message,
        },
        {
          name: "images_per_user",
          kind: "rate",
          value: drivers.images_per_user,
          unit: "images",
          per: "users",
          every: "second",
          per_second: rates.upload_image + rates.view_image,
        },
      ],
      actions: { ...rates },
      action_drivers: Object.fromEntries(
        ACTIONS.map((a) => [a, [ACTION_DRIVER[a], "users"].sort()]),
      ),
      hops,
      requests: requestsMock(rates, estimate),
      platforms: [],
      peak_factor: pf,
      resources,
      edges,
      bottlenecks,
      division: divisionMock(resources, rates, estimate.resources),
      sweep: sweepMock(bottlenecks, users, estimate),
      time_profile:
        input.load_inputs.time_profile?.map((factor, hour) => ({ hour, factor })) ?? null,
    },
    access: MOCK_ACCESS_CHECKS,
  };
}

/**
 * Hops as the engine records them: people enter from "internet"; third-party services keep
 * their external id. Log volume is in bytes, the rest are counted operations.
 */
function hopsMock(edges: Record<string, EdgeLoad>): LoadHop[] {
  return Object.values(edges)
    .filter((e) => e.ops_per_second > 0)
    .map((e) => {
      const [from = "", to = ""] = e.edge_id.split("->");
      const bytes = e.operation.endsWith("KB");
      const scale = bytes ? 1024 : 1;
      return {
        source: from === "ext:users" ? "internet" : from,
        target: to,
        operation: e.operation,
        unit: bytes ? "B/s" : "ops/s",
        per_second: e.ops_per_second * scale,
        by_action: Object.fromEntries(Object.entries(e.by_action).map(([a, v]) => [a, v * scale])),
      };
    });
}

function estimateMock(
  input: ScenarioInput,
  graph: GraphView,
  rates: Rates,
  excluded: Set<string>,
  classOf: (a: string) => string | null,
): Evaluation["estimate"] {
  const base: Rates = { send_message: 1000, upload_image: 500, view_image: 500 };
  const items: LineItem[] = [];
  const notes: UnpricedNote[] = [];
  const resources: Record<string, ResourceCost> = {};
  let fixed = 0;
  let usage = 0;
  for (const r of graph.resources) {
    if (r.derived) continue;
    if (r.free) {
      resources[r.address] = {
        state: excluded.has(r.address) ? "excluded" : "free",
        monthly: 0,
        reason: null,
      };
      continue;
    }
    if (excluded.has(r.address)) {
      resources[r.address] = {
        state: "excluded",
        monthly: 0,
        reason: "switched off in this scenario",
      };
      continue;
    }
    const specs = COST_SPECS[r.address] ?? [];
    let monthly = 0;
    let unpriced: string | null = specs.length ? null : "no_cost_model";
    for (const s of specs) {
      let value: number | null = s.base;
      if (s.priceByClass) {
        const cls = classOf(r.address);
        value = cls ? (CLASS_PRICE[cls] ?? null) : null;
      }
      if (value === null && s.fill) {
        const fv = s.fill.variable ? input.unknown_fills.variables[s.fill.variable] : undefined;
        if (typeof fv === "number") value = fv * s.fill.perUnit;
      }
      const given = s.figure ? input.usage?.[r.address]?.[s.figure.key] : undefined;
      if (s.figure && given !== undefined) value = given * s.figure.perUnit;
      let scale = 1;
      if (value !== null && s.usage && given === undefined) {
        const b = amount(base, s.usage);
        scale = b > 0 ? amount(rates, s.usage) / b : 1;
      }
      const cost = value === null ? null : value * scale;
      if (cost === null) unpriced ??= s.reason ?? "price_not_found";
      else if (s.usage) usage += cost;
      else fixed += cost;
      monthly += cost ?? 0;
      items.push({
        address: r.address,
        component_id: s.component_id,
        description: s.description,
        quantity: null,
        unit: "month",
        unit_price: null,
        monthly: cost,
        category: s.category,
        sku: cost === null ? null : mockLineSku(r.type, s.component_id, classOf(r.address)),
        snapshot_id: MOCK_SNAPSHOTS.aws,
        sources: s.sources,
        rule_id: s.rule_id ?? null,
        state: cost === null ? "unpriced" : "priced",
        reason: cost === null ? (s.reason ?? null) : null,
        why: cost === null ? mockNote(r.address, s.component_id, s.reason).message : null,
        worked_out:
          cost !== null && s.figure && s.figure.value !== null && given === undefined
            ? {
                low: cost * 0.5,
                high: cost * 3,
                figures: [
                  {
                    key: s.figure.key,
                    value: s.figure.value * scale,
                    low: s.figure.value * scale * 0.5,
                    high: s.figure.value * scale * 3,
                    reason: s.figure.reason,
                    reference: s.figure.reference,
                  },
                ],
              }
            : null,
      });
    }
    // A missing usage figure leaves the resource priced on an assumption; any other gap leaves it unpriced.
    const state: PricingState =
      unpriced && unpriced !== "usage_not_provided"
        ? "unpriced"
        : ASSUMED.has(r.address) || unpriced
          ? "priced_with_assumptions"
          : "priced";
    resources[r.address] = { state, monthly, reason: unpriced };
    if (!specs.length) notes.push(mockNote(r.address, null, "no_cost_model"));
  }
  // The always-free 5 GB of CloudWatch Logs ingestion, as the server's account step adds it.
  const logs = sumRule(items, "aws.logs_ingestion");
  if (logs > 0) {
    const free = -Math.min(logs, MOCK_FREE_LOGS_USD);
    usage += free;
    items.push({
      address: "adjustment.aws",
      component_id: FREE_ALLOWANCE_COMPONENT,
      description: "AWS free allowance: CloudWatch Logs 5 GB ingested",
      label: "AWS free allowance: CloudWatch Logs 5 GB ingested",
      quantity: 5,
      unit: "GB",
      unit_price: free / 5,
      monthly: free,
      category: "usage",
      sku: "CWLI5T2K8Q4V7NXB.JRTCKXETXF",
      snapshot_id: MOCK_SNAPSHOTS.aws,
      sources: {},
      rule_id: "aws.free.cloudwatch_logs_ingestion",
      state: "priced",
      reason: null,
      why: null,
    });
  }
  const counts = { priced: 0, priced_with_assumptions: 0, free: 0, excluded: 0, unpriced: 0 };
  for (const rc of Object.values(resources)) counts[rc.state] += 1;
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const hidden: HiddenCost[] = [
    {
      rule_id: "aws.nat_processing",
      title: "NAT data processing",
      detail: "Push calls through nat-a",
      monthly: sumRule(items, "aws.nat_processing"),
      included_in: null,
    },
    {
      rule_id: "aws.logs_ingestion",
      title: "CloudWatch log ingestion",
      detail: "api ×3, awslogs driver",
      monthly: sumRule(items, "aws.logs_ingestion"),
      included_in: null,
    },
    {
      rule_id: "aws.cross_zone_transfer",
      title: "Cross-zone transfer",
      detail: "api-3 to db and nat-a; db replication",
      monthly:
        sumRule(items, "aws.cross_zone_transfer") + sumRule(items, "aws.rds.multi_az_transfer"),
      included_in: null,
    },
    {
      rule_id: "aws.public_ipv4",
      title: "Public IPv4 addresses",
      detail: "nat-a, alb nodes ×2",
      monthly: sumRule(items, "aws.public_ipv4"),
      included_in: null,
    },
    {
      rule_id: "aws.ebs_root",
      title: "EBS root volumes",
      detail: "Priced inside the api instances",
      monthly: null,
      included_in: "aws_instance.api[*]",
    },
  ];
  return {
    currency: "USD",
    display: null,
    total_monthly: fixed + usage,
    worked_out: null,
    range: { low: fixed + usage * 0.7, high: fixed + usage * 1.5 },
    totals_by_provider: { aws: fixed + usage },
    resources,
    line_items: items,
    coverage: {
      ...counts,
      total,
      score:
        (counts.priced + counts.priced_with_assumptions + counts.free) /
        Math.max(1, total - counts.excluded),
      partly_priced: 0,
      charges_without_price: 0,
      left_out: [],
    },
    hidden,
    unpriced_notes: [
      ...items
        .filter((i) => i.monthly === null)
        .map((i) => mockNote(i.address, i.component_id, i.reason ?? undefined)),
      ...notes,
    ],
    alternatives: mockAlternatives(items),
    month: 1,
    viewers: { india: 0.8, united_states: 0.12, europe: 0.08 },
  };
}

/** What the server would offer next to these lines: the cheaper CloudFront plan, if any. */
function mockAlternatives(items: LineItem[]): PricingAlternative[] {
  const cdn = items.filter(
    (i) => i.address.startsWith("aws_cloudfront_distribution.") && i.category !== "hidden",
  );
  const address = cdn[0]?.address;
  const current = cdn.reduce((s, i) => s + (i.monthly ?? 0), 0);
  const plan = 200;
  if (!address || current <= plan) return [];
  return [
    {
      id: "aws.cloudfront_flat_rate.business",
      address,
      title: "CloudFront Business flat-rate plan",
      monthly: plan,
      replaces: current,
      saving: current - plan,
      explanation:
        "125 million requests and 50 TB a month at a fixed price, origin transfer from AWS origins included, no overage charges.",
      reference: "https://aws.amazon.com/cloudfront/pricing/",
    },
  ];
}

/** The server's plain note for a mock line item's gap (evaluation/explain.py wording). */
export function mockNote(
  address: string,
  component: string | null,
  reason: string | undefined,
): UnpricedNote {
  const base = { address, component_id: component, usage_keys: [] as string[] };
  if (reason === "usage_not_provided")
    return {
      ...base,
      code: "usage_not_set",
      message: "Needs a usage figure to be priced: backup stored bytes.",
      usage_keys: ["backup_stored_bytes"],
    };
  if (reason === "variable_without_value")
    return {
      ...base,
      code: "value_unknown",
      message:
        "A value it depends on has no value in the code, such as a variable without a default.",
    };
  if (reason === "no_cost_model")
    return {
      ...base,
      code: "not_in_catalog",
      message: "Stackweight does not price this kind of resource yet.",
    };
  return {
    ...base,
    code: "no_price_in_region",
    message: "AWS lists no price for this in eu-west-1.",
  };
}

const sumRule = (items: LineItem[], rule: string): number =>
  items.filter((i) => i.rule_id === rule).reduce((s, i) => s + (i.monthly ?? 0), 0);

function rankBottlenecks(resources: Record<string, ResourceLoad>, users: number): Bottleneck[] {
  const pairs = Object.values(resources).flatMap((r) =>
    r.dimensions
      .filter((d) => d.utilisation !== null)
      .map((d) => ({
        address: r.address,
        dimension: d.dimension,
        utilisation: d.utilisation ?? 0,
      })),
  );
  pairs.sort((a, b) => b.utilisation - a.utilisation || a.address.localeCompare(b.address));
  return pairs.map((p, i) => ({
    ...p,
    rank: i + 1,
    saturation_scale: p.utilisation > 0 ? 1 / p.utilisation : null,
    saturation_driver_value: p.utilisation > 0 ? Math.round(users / p.utilisation) : null,
  }));
}

function divisionMock(
  resources: Record<string, ResourceLoad>,
  rates: Rates,
  costs: Record<string, ResourceCost>,
): Division {
  const links: Division["links"] = [];
  for (const [address, dims] of Object.entries(LOAD_SPECS)) {
    const primary = dims[0];
    if (!primary || !(address in resources)) continue;
    const total = amount(rates, primary.per_event) / primary.split;
    for (const a of ACTIONS) {
      const ops = (rates[a] * (primary.per_event[a] ?? 0)) / primary.split;
      if (ops <= 0) continue;
      const monthly = (costs[address]?.monthly ?? 0) * (total > 0 ? ops / total : 0);
      links.push({
        driver: ACTION_DRIVER[a],
        action: a,
        resource: address,
        ops_per_second: ops,
        monthly_cost: monthly,
      });
    }
  }
  return {
    drivers: [...new Set(links.flatMap((l) => (l.driver === null ? [] : [l.driver])))],
    actions: [...new Set(links.map((l) => l.action))],
    resources: [...new Set(links.map((l) => l.resource))],
    links,
  };
}

function sweepMock(bottlenecks: Bottleneck[], users: number, est: Evaluation["estimate"]): Sweep {
  const scales = Array.from(
    { length: 20 },
    (_, i) => Math.round((0.1 + (i * 4.9) / 19) * 1000) / 1000,
  );
  const seen = new Set<string>();
  const top = bottlenecks
    .filter((b) => !b.address.includes("#") && !seen.has(b.address) && seen.add(b.address))
    .slice(0, 4);
  const usage = est.line_items
    .filter((i) => i.category !== "fixed" && i.monthly !== null)
    .reduce((s, i) => s + (i.monthly ?? 0), 0);
  const fixed = est.total_monthly - usage;
  return {
    driver: "users",
    base_value: users,
    scales,
    series: top.map((b) => ({
      address: b.address,
      dimension: b.dimension,
      utilisation: scales.map((s) => (b.utilisation ?? 0) * s),
    })),
    monthly_cost: scales.map((s) => fixed + usage * s),
  };
}

export function compareMock(a: Evaluation, b: Evaluation, names: [string, string]): Comparison {
  const addresses = new Set([
    ...Object.keys(a.estimate.resources),
    ...Object.keys(b.estimate.resources),
  ]);
  return {
    base: {
      scenario_id: a.scenario_id,
      name: names[0],
      total_monthly: a.estimate.total_monthly,
      unpriced: a.estimate.coverage.unpriced,
    },
    other: {
      scenario_id: b.scenario_id,
      name: names[1],
      total_monthly: b.estimate.total_monthly,
      unpriced: b.estimate.coverage.unpriced,
    },
    resources: [...addresses]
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
      .filter(
        (d) =>
          Math.abs(d.cost_delta) > 0.005 ||
          (d.utilisation_delta !== null && Math.abs(d.utilisation_delta) > 0.0005),
      ),
  };
}
