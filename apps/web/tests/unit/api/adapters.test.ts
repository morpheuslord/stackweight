import { describe, expect, it } from "vitest";
import {
  diffEvaluations,
  emptyLoad,
  num,
  toComparison,
  toEvaluation,
  toGraph,
  toLoad,
  toScans,
  toScenario,
  toSpec,
  toUnknowns,
} from "@/lib/api/adapters";
import { inCurrency } from "@/lib/format";
import type { LoadProfile, Schema } from "@/lib/api/types";
import { evaluationOut, GRAPH, scanOut, scenarioOut, UNKNOWNS } from "./server-fixtures";

describe("scans", () => {
  it("keeps the server's numbers and lists the newest first", () => {
    const rows = toScans([
      scanOut("b", "2026-12-02T00:00:00Z", "done", 2),
      scanOut("c", "2026-12-03T00:00:00Z", "parsing", 4),
      { ...scanOut("a", "2026-12-01T00:00:00Z"), name: "First try", parent_scan_id: null },
    ]);
    expect(rows.map((r) => [r.id, r.number, r.label])).toEqual([
      ["c", 4, "Scan #4"],
      ["b", 2, "Scan #2"],
      ["a", 1, "First try"],
    ]);
    expect(rows[0]).toMatchObject({ status: "parsing", resource_count: 3, monthly: null });
  });
});

describe("graph", () => {
  const view = toGraph("scan-1", GRAPH);

  it("fills placement gaps with unknown values", () => {
    const db = view.resources.find((r) => r.address === "aws_db_instance.main");
    expect(db?.placement.subnet_id).toEqual({
      value: null,
      source: "unknown",
      reason: null,
      origin: null,
    });
    expect(db?.attributes.instance_class?.source).toBe("variable");
  });

  it("marks derived and free resources and keeps count labels", () => {
    const standby = view.resources.find((r) => r.address === "aws_db_instance.main_standby");
    expect(standby?.derived).toEqual({ parent: "aws_db_instance.main", rule_id: "" });
    expect(standby?.free).toBe(true);
    expect(view.resources[0]?.label).toBe("api[0]");
  });

  it("gives every edge a unique id and flags edges between zones", () => {
    const ids = view.edges.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(view.edges[0]?.crosses_zone).toBe(true);
    expect(view.edges[2]?.crosses_zone).toBe(false);
  });

  it("turns hulls into security groups and groups into labels", () => {
    expect(view.security_groups).toEqual([
      { address: "aws_security_group.api", label: "api", members: ["aws_instance.api[0]"] },
    ]);
    expect(view.labels["aws_vpc.main"]).toBe("main VPC");
    expect(view.labels["ap-south-1"]).toBe("Mumbai (ap-south-1)");
  });
});

describe("unknowns", () => {
  it("makes fillable variables fillable and lists warnings as not priced", () => {
    const { items } = toUnknowns("scan-1", UNKNOWNS);
    expect(items[0]).toMatchObject({
      group: "variable",
      variable: "db_class",
      title: "var.db_class",
      fill: { label: "db_class", kind: "text" },
    });
    expect(items[1]).toMatchObject({
      title: "aws_instance.api[0].ami",
      fill: null,
      group: "other",
    });
    expect(items[2]).toMatchObject({ group: "note", rescan_hint: "x.tf:9" });
  });

  it.each([
    ["cluster_node_count", "count"],
    ["cluster_node_cpu", "number"],
    ["cluster_node_memory_gib", "number"],
    ["cluster_region", "text"],
    ["instance_type", "text"],
  ])("asks for %s as a %s, as the engine takes no text for a number", (attribute, kind) => {
    const one = {
      address: "kubernetes_cluster.main",
      attribute,
      variable: null,
      reason: "Not given",
      fillable: true,
      read_by: "price" as const,
      secret: false,
    };
    const { items } = toUnknowns("scan-1", { ...UNKNOWNS, unknowns: [one], warnings: [] });
    expect(items[0]?.fill).toMatchObject({ kind });
  });
});

describe("scenarios", () => {
  it("maps a server scenario and back to the same spec", () => {
    const out = scenarioOut("scn-r6g", 4, {
      "aws_db_instance.main": { instance_class: "db.r6g.large" },
    });
    const scenario = toScenario(out);
    expect(scenario).toMatchObject({
      version: "4",
      is_baseline: false,
      unknown_fills: { variables: { db_class: "db.m6g.large" }, attributes: {} },
      load_inputs: { drivers: { users: 1000 }, peak_factor: 2, scale: 1, time_profile: null },
    });
    expect(toSpec(scenario)).toEqual(out.spec);
  });

  it("keeps an unset peak factor unset, so the definition's applies", () => {
    const out = scenarioOut("scn-base", 1);
    out.spec.load_inputs = { scale: 1 };
    const scenario = toScenario(out);
    expect(scenario.load_inputs).toEqual({
      drivers: {},
      peak_factor: null,
      scale: 1,
      definition_set_version_id: null,
      time_profile: null,
      load_profile: null,
    });
    expect(toSpec(scenario).load_inputs).toEqual({
      driver_values: {},
      peak_factor: null,
      scale: 1,
      time_profile: null,
    });
  });

  it("round-trips a load profile played over time", () => {
    const out = scenarioOut("scn-base", 1);
    const profile: LoadProfile = { kind: "spike", to: 5, hold: 1800 };
    // The server sends every field; the web keeps whatever is there.
    out.spec.load_inputs = { scale: 1, load_profile: profile as Schema<"LoadProfileDef-Output"> };
    const scenario = toScenario(out);
    expect(scenario.load_inputs.load_profile).toMatchObject({ kind: "spike", to: 5 });
    expect(toSpec(scenario).load_inputs).toMatchObject({
      load_profile: { kind: "spike", to: 5, hold: 1800 },
    });
  });

  it("round-trips a time profile and a driver scale", () => {
    const profile = Array.from({ length: 24 }, (_, h) => (h < 12 ? 0.5 : 1.5));
    const out = scenarioOut("scn-base", 1);
    out.spec.load_inputs = { driver_values: { users: 50 }, scale: 2, time_profile: profile };
    const scenario = toScenario(out);
    expect(scenario.load_inputs).toMatchObject({ scale: 2, time_profile: profile });
    expect(toSpec(scenario).load_inputs).toEqual({
      driver_values: { users: 50 },
      peak_factor: null,
      scale: 2,
      time_profile: profile,
    });
  });
});

describe("evaluation", () => {
  const evaluation = toEvaluation(evaluationOut("120.50", "73"), "scn-base", 2, "now");

  it("turns decimal strings into numbers and sums cost per resource", () => {
    expect(evaluation.estimate.total_monthly).toBe(120.5);
    expect(evaluation.estimate.range).toEqual({ low: 108.45, high: 144.6 });
    expect(evaluation.estimate.resources["aws_db_instance.main"]).toEqual({
      state: "priced_with_assumptions",
      monthly: 73,
      reason: null,
    });
    expect(evaluation.estimate.line_items[1]).toMatchObject({ state: "unpriced", monthly: null });
  });

  it("keeps the total in the organisation's own currency, and the rate behind it", () => {
    expect(evaluation.estimate.display).toBeNull();
    const out = evaluationOut("120.50", "73");
    const note = "converted at 90 on 2026-12-01";
    out.estimate.display = {
      code: "INR",
      total: "10845",
      range: ["9760.5", "13014"],
      usd_rate: "90",
      rate_date: "2026-12-01",
      note,
    };
    expect(toEvaluation(out, "scn-base", 2, "now").estimate.display).toEqual({
      code: "INR",
      total: 10845,
      rate: "90",
      note,
    });
    expect(inCurrency(10845, "INR")).toBe("₹10,845");
    expect(inCurrency(10845.4, "no")).toBe("no 10,845");
  });

  it("puts the server's plain reason on each unpriced line item", () => {
    expect(evaluation.estimate.line_items[0]?.why).toBeNull();
    expect(evaluation.estimate.line_items[1]?.why).toBe(
      "Needs a usage figure to be priced: bytes per month.",
    );
    expect(evaluation.estimate.unpriced_notes.map((n) => n.code)).toEqual(["usage_not_set"]);
  });

  it("counts coverage and lists hidden costs", () => {
    expect(evaluation.estimate.coverage).toMatchObject({ unpriced: 1, total: 2, score: 0.5 });
    expect(evaluation.estimate.hidden).toEqual([
      expect.objectContaining({
        rule_id: "nat_processing",
        title: "Data through the NAT gateway",
        monthly: null,
      }),
    ]);
  });

  it("lists a hidden cost once for all the resources it is on, without free allowances", () => {
    const out = evaluationOut("100", "73");
    const line = out.estimate.line_items[1];
    if (!line) throw new Error("fixture has no hidden line");
    out.estimate.line_items = [
      { ...line, monthly_usd: "4", priced: true },
      { ...line, address: "aws_instance.api[1]", monthly_usd: "6", priced: true },
      {
        ...line,
        address: "adjustment.aws",
        component_id: "adjustment:free_allowance",
        monthly_usd: "-3",
        priced: true,
      },
    ];
    expect(toEvaluation(out, "scn", 2, "now").estimate.hidden).toEqual([
      expect.objectContaining({
        title: "Data through the NAT gateway",
        detail: "on 2 resources",
        monthly: 10,
      }),
    ]);
  });

  it("keeps an empty load result when the load engine did not run", () => {
    expect(evaluation.load).toEqual(emptyLoad(2));
    expect(evaluation.sweep_status).toBe("unavailable");
    expect(toLoad(null, 1)).toEqual(emptyLoad(1));
  });

  it("names a free allowance line by its label and reads a tier pool", () => {
    const out = evaluationOut("100", "73");
    const [first] = out.estimate.line_items;
    if (!first) throw new Error("fixture has no line items");
    out.estimate.line_items.push(
      { ...first, tier_pool: { quantity: "12000.5", lines: 3 } },
      {
        ...first,
        address: "adjustment.aws",
        component_id: "adjustment:free_allowance",
        category: "usage",
        quantity: "1024",
        unit: "GB",
        unit_price_usd: "-0.109",
        monthly_usd: "-111.616",
        rule_id: "aws.free.cloudfront_data_out",
        label: "AWS free allowance: CloudFront 1 TB data out",
      },
    );
    const items = toEvaluation(out, "scn", 2, "now").estimate.line_items;
    expect(items[2]?.tier_pool).toEqual({ quantity: 12000.5, lines: 3 });
    expect(items[3]).toMatchObject({
      description: "AWS free allowance: CloudFront 1 TB data out",
      monthly: -111.616,
      tier_pool: null,
    });
  });

  it("keeps what people said of a price of their own", () => {
    const out = evaluationOut("100", "73");
    const first = out.estimate.line_items[0];
    if (!first) throw new Error("fixture has no line items");
    const own_price = {
      amount: "425",
      currency: "INR",
      unit: "month",
      per: "1",
      note: "Our bill",
      entered_by: null,
      entered_on: "2026-12-29",
      instead_of_pulled: false,
    };
    const whole = { ...first, component_id: "own_price", label: null, own_price };
    out.estimate.line_items = [first, whole];
    const items = toEvaluation(out, "scn", 2, "now").estimate.line_items;
    expect(items[0]?.own_price).toBeNull();
    expect(items[1]).toMatchObject({ description: "Whole resource", own_price });
  });

  it("reads numbers defensively", () => {
    expect(num("1.5")).toBe(1.5);
    expect(num("abc")).toBeNull();
    expect(num(null)).toBeNull();
  });
});

describe("compare", () => {
  it("maps the server's comparison of two saved scenarios", () => {
    const c = toComparison(
      {
        base_scenario_id: "a",
        other_scenario_id: "b",
        total: { key: "total", base_usd: "100", other_usd: "150", delta_usd: "50" },
        by_category: [],
        by_resource: [
          { key: "aws_db_instance.main", base_usd: "70", other_usd: "120", delta_usd: "50" },
        ],
        state_changes: {},
        base_unpriced: 0,
        other_unpriced: 2,
      },
      { base: "Baseline", other: "Bigger database" },
    );
    expect(c.other.total_monthly).toBe(150);
    expect(c.other.unpriced).toBe(2);
    expect(c.resources).toEqual([
      { address: "aws_db_instance.main", cost_delta: 50, utilisation_delta: null },
    ]);
  });

  it("diffs two evaluations when a scenario has unsaved edits", () => {
    const a = toEvaluation(evaluationOut("100", "70"), "a", 1);
    const b = toEvaluation(evaluationOut("150", "120"), "b", 1);
    const c = diffEvaluations(a, b, { base: "A", other: "B" });
    expect(c.base.total_monthly).toBe(100);
    expect(c.base.unpriced).toBe(1);
    expect(c.resources).toEqual([
      { address: "aws_db_instance.main", cost_delta: 50, utilisation_delta: null },
    ]);
  });
});
