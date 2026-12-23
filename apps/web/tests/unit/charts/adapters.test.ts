import { describe, expect, it } from "vitest";
import {
  NO_LOAD,
  bandOfUtilisation,
  CAPACITY_MAX_BARS,
  dimensionName,
  HEATMAP_MAX_ROWS,
  listWords,
  SANKEY_NODE_GAP,
  SWEEP_MAX_LINES,
  toCapacity,
  toHeatmap,
  toSankey,
  toSunburst,
  toSweep,
  toTimeOfDay,
  toWaterfall,
  type ChartPalette,
} from "@/lib/charts/adapters";
import { emptyLoad } from "@/lib/api/load-adapter";
import type { Division, ResourceLoad, Sweep } from "@/lib/api/types";
import { compareMock } from "@/lib/mocks/engine";
import { evaluate, evaluation, graph } from "../../fixtures";

const palette: ChartPalette = {
  ink: "#111111",
  ink2: "#333333",
  ink3: "#555555",
  line: "#dddddd",
  surface: "#ffffff",
  bands: { low: "#0a0", mid: "#a60", high: "#c00" },
  hatch: "rgba(255,255,255,0.6)",
  series: ["#1", "#2", "#3", "#4", "#5", "#6"],
  font: "sans-serif",
};

interface Link {
  source: string;
  target: string;
  value: number;
}

describe("chart adapters", () => {
  it("sankey links sum per action equals action ops", () => {
    const { option, table } = toSankey(evaluation.load.division, palette, graph);
    const links = (option.series as { links: Link[] }[])[0]?.links ?? [];
    for (const action of evaluation.load.division.actions) {
      const into = links.filter((l) => l.target === action).reduce((s, l) => s + l.value, 0);
      const out = links.filter((l) => l.source === action).reduce((s, l) => s + l.value, 0);
      const expected = evaluation.load.division.links
        .filter((l) => l.action === action)
        .reduce((s, l) => s + l.ops_per_second, 0);
      expect(into).toBeCloseTo(expected, 6);
      expect(out).toBeCloseTo(expected, 6);
    }
    expect(table.rows.length).toBe(links.length);
  });

  it("capacity radar has one indicator per dimension and one series per resource", () => {
    const picked = Object.fromEntries(
      ["aws_db_instance.main", "aws_instance.api[0]"].map((a) => [a, evaluation.load.resources[a]]),
    ) as Record<string, ResourceLoad>;
    const { option } = toCapacity(picked, palette, graph);
    const indicator = (option.radar as { indicator: { name: string }[] }).indicator;
    expect(indicator.map((i) => i.name)).toEqual(
      expect.arrayContaining(["writes/s", "connections", "requests/s"]),
    );
    const data = (option.series as { data: { name: string; value: number[] }[] }[])[0]?.data ?? [];
    expect(data.map((d) => d.name).sort()).toEqual(["api-1", "db primary"]);
    const writes = indicator.findIndex((i) => i.name === "writes/s");
    const db = data.find((d) => d.name === "db primary");
    expect(db?.value[writes]).toBeCloseTo(2.083, 2);
  });

  it("sunburst leaves sum to the total before free allowances and other credits", () => {
    const { option } = toSunburst(evaluation.estimate, palette, graph);
    type N = { value?: number; children?: N[] };
    const leaves = (nodes: N[]): number =>
      nodes.reduce((s, n) => s + (n.children?.length ? leaves(n.children) : (n.value ?? 0)), 0);
    const data = (option.series as { data: N[] }[])[0]?.data ?? [];
    const credits = evaluation.estimate.line_items
      .filter((i) => (i.monthly ?? 0) < 0)
      .reduce((s, i) => s + (i.monthly ?? 0), 0);
    expect(credits).toBeLessThan(0);
    expect(leaves(data)).toBeCloseTo(evaluation.estimate.total_monthly - credits, 6);
  });

  it("sweep marks each saturation scale", () => {
    const sweep = evaluation.load.sweep;
    expect(sweep).not.toBeNull();
    if (!sweep) return;
    const { option } = toSweep(sweep, evaluation.load.bottlenecks, palette, graph);
    const series = option.series as {
      name: string;
      markPoint?: { data: { coord: [number, number] }[] };
    }[];
    for (const s of sweep.series) {
      const b = evaluation.load.bottlenecks.find(
        (x) => x.address === s.address && x.dimension === s.dimension,
      );
      const line = series.find((x) =>
        x.name.startsWith(graph.resources.find((r) => r.address === s.address)?.label ?? "?"),
      );
      if (b?.saturation_scale && b.saturation_scale <= 5) {
        expect(line?.markPoint?.data[0]?.coord[0]).toBeCloseTo(
          b.saturation_scale * sweep.base_value,
          3,
        );
        expect(line?.markPoint?.data[0]?.coord[1]).toBe(100);
      }
    }
    expect(series.some((s) => s.name === "Monthly cost")).toBe(true);
  });

  it("heatmap has a cell per resource and load level", () => {
    const sweep = evaluation.load.sweep;
    if (!sweep) throw new Error("no sweep");
    const { option } = toHeatmap(sweep, palette, graph);
    const data = (option.series as { data: unknown[] }[])[0]?.data ?? [];
    expect(data.length).toBe(sweep.series.length * sweep.scales.length);
  });

  it("waterfall ends at scenario total", () => {
    const other = evaluate({
      id: "scn_r6g",
      overrides: { "aws_db_instance.main": { instance_class: "db.r6g.large" } },
    });
    const comparison = compareMock(evaluation, other, ["Baseline", "db.r6g.large"]);
    const { option, table } = toWaterfall(comparison, palette, graph);
    const visible = (option.series as { data: (number | { value: number })[] }[])[1]?.data ?? [];
    const last = visible.at(-1);
    const lastValue = typeof last === "number" ? last : (last?.value ?? NaN);
    expect(lastValue).toBeCloseTo(other.estimate.total_monthly, 6);
    expect(table.rows.at(-1)?.[0]).toBe("db.r6g.large");
  });

  it("time of day scales the expected peak demand by the hourly profile", () => {
    const { option } = toTimeOfDay(evaluation, palette);
    const data = (option.series as { data: number[] }[])[0]?.data ?? [];
    expect(data).toHaveLength(24);
  });
});

describe("charts without a load result", () => {
  const empty = emptyLoad(1);

  it("sankey says there is no load instead of drawing an empty diagram", () => {
    const spec = toSankey(empty.division, palette, graph);
    expect(spec.empty).toBe(NO_LOAD);
    expect(spec.table.rows).toEqual([]);
  });

  it("capacity chart with no load says so instead of drawing an empty radar", () => {
    const spec = toCapacity(empty.resources, palette, graph);
    expect(spec.empty).toBe(NO_LOAD);
    expect(spec.option).toEqual({});
  });
});

/* ---------- degenerate data ---------- */

const dim = (
  dimension: string,
  utilisation: number | null,
  capacity: number | null = utilisation === null ? null : 100,
) => ({
  dimension,
  unit: "ops/s",
  demand_expected: 1,
  demand_peak: 1,
  capacity,
  utilisation,
  benchmark: null,
  reason: utilisation === null ? "no benchmark" : null,
  trace: null,
});

const res = (address: string, dims: ReturnType<typeof dim>[]): ResourceLoad => ({
  address,
  dimensions: dims,
  peak_utilisation: Math.max(...dims.map((d) => d.utilisation ?? 0)),
});

const view = { resources: [] };

describe("capacity chart", () => {
  // The two-axis case of the dev3 report: only object writes and network have a figure.
  const twoAxes: Record<string, ResourceLoad> = {
    "aws_s3_bucket.uploads": res("aws_s3_bucket.uploads", [
      dim("object_put_per_s", 0.004),
      dim("network_bps", null),
    ]),
    "aws_nat_gateway.nat": res("aws_nat_gateway.nat", [dim("network_bps", 0.72)]),
    "aws_instance.api[0]": res("aws_instance.api[0]", [
      dim("api_request_per_s", null),
      dim("cpu_ms_per_s", null),
    ]),
  };

  it("switches to bars when there are fewer than three dimensions", () => {
    const spec = toCapacity(twoAxes, palette, view);
    expect(spec.option.radar).toBeUndefined();
    const series = (spec.option.series as { type: string; data: { value: number }[] }[])[0];
    expect(series?.type).toBe("bar");
    // Every resource and dimension with a capacity figure, busiest last (drawn on top).
    const names = (spec.option.yAxis as { data: string[] }).data;
    expect(names).toEqual([
      "aws_s3_bucket.uploads · object writes/s",
      "aws_nat_gateway.nat · network",
    ]);
    expect(series?.data.map((d) => d.value)).toEqual([0.4, 72]);
  });

  it("colours and patterns each bar by its band", () => {
    const spec = toCapacity(twoAxes, palette, view);
    const data = (
      spec.option.series as { data: { itemStyle: { color: string; decal?: unknown } }[] }[]
    )[0]?.data;
    expect(data?.[0]?.itemStyle.color).toBe(palette.bands.low);
    expect(data?.[0]?.itemStyle.decal).toBeUndefined();
    expect(data?.[1]?.itemStyle.color).toBe(palette.bands.mid);
    expect(data?.[1]?.itemStyle.decal).toBeDefined();
  });

  it("names the resources that have no capacity figure in plain words", () => {
    const spec = toCapacity(twoAxes, palette, view);
    expect(spec.note).toContain("No capacity figure, so not assessed:");
    expect(spec.note).toContain("aws_instance.api[0] (requests/s and CPU)");
    expect(spec.note).toContain("aws_s3_bucket.uploads (network)");
    expect(spec.table.rows).toHaveLength(2);
  });

  it("says so when nothing under load has a capacity figure", () => {
    const spec = toCapacity(
      { "aws_instance.api[0]": twoAxes["aws_instance.api[0]"] as ResourceLoad },
      palette,
      view,
    );
    expect(spec.empty).toMatch(/No resource under load has a capacity figure/);
    expect(spec.note).toMatch(/aws_instance.api\[0\]/);
  });

  it("keeps a radar for a few resources over three or more dimensions", () => {
    const spec = toCapacity(
      { a: res("a", [dim("cpu_ms_per_s", 0.2), dim("memory_mb", 0.5), dim("network_bps", 0.1)]) },
      palette,
      view,
    );
    expect(spec.option.radar).toBeDefined();
  });

  it("draws the busiest bars when there are many and says the table has the rest", () => {
    const many = Object.fromEntries(
      Array.from({ length: 30 }, (_, i) => [
        `r${String(i)}`,
        res(`r${String(i)}`, [dim("network_bps", i / 30)]),
      ]),
    );
    const spec = toCapacity(many, palette, view);
    const names = (spec.option.yAxis as { data: string[] }).data;
    expect(names).toHaveLength(CAPACITY_MAX_BARS);
    expect(names.at(-1)).toBe("r29 · network");
    expect(spec.note).toMatch(/Showing the 14 busiest of 30/);
    expect(spec.table.rows).toHaveLength(30);
    expect(spec.minHeight).toBeGreaterThan(CAPACITY_MAX_BARS * 20);
  });
});

describe("sankey labels", () => {
  const division: Division = {
    drivers: [],
    actions: ["view_page", "place_order", "upload_image"],
    resources: ["cache", "primary", "primary#standby", "uploads"],
    links: [
      {
        driver: null,
        action: "view_page",
        resource: "cache",
        ops_per_second: 630,
        monthly_cost: 0,
      },
      {
        driver: null,
        action: "place_order",
        resource: "primary",
        ops_per_second: 3.65,
        monthly_cost: 0,
      },
      {
        driver: null,
        action: "upload_image",
        resource: "uploads",
        ops_per_second: 0.73,
        monthly_cost: 0,
      },
      {
        driver: null,
        action: "place_order",
        resource: "primary#standby",
        ops_per_second: 1.9,
        monthly_cost: 0,
      },
    ],
  };
  const spec = toSankey(division, palette, view);
  const series = (spec.option.series as Record<string, unknown>[])[0] ?? {};

  it("keeps a label line between neighbouring nodes", () => {
    expect(series.nodeGap).toBe(SANKEY_NODE_GAP);
    expect(SANKEY_NODE_GAP).toBeGreaterThanOrEqual(15); // the label line height
    expect((series.label as { lineHeight: number }).lineHeight).toBeLessThanOrEqual(
      SANKEY_NODE_GAP,
    );
  });

  it("puts name and rate on one line, cut with an ellipsis, with room for the rate", () => {
    const label = series.label as { formatter: (x: { name: string }) => string; overflow: string };
    expect(label.formatter({ name: "place_order" })).toBe("place_order  5.55/s");
    expect(label.formatter({ name: "primary#standby" })).toBe("primary#standby  1.9/s");
    expect(label.overflow).toBe("truncate");
    // The right margin fits the longest resource label.
    expect(series.right as number).toBeGreaterThanOrEqual("primary#standby  1.9/s".length * 6);
  });

  it("asks for more height when a column holds many nodes", () => {
    const wide: Division = {
      ...division,
      resources: Array.from({ length: 40 }, (_, i) => `api[${String(i)}]`),
      links: Array.from({ length: 40 }, (_, i) => ({
        driver: null,
        action: "view_page",
        resource: `api[${String(i)}]`,
        ops_per_second: 1,
        monthly_cost: 0,
      })),
    };
    expect(toSankey(wide, palette, view).minHeight).toBeGreaterThanOrEqual(40 * SANKEY_NODE_GAP);
  });
});

describe("sweep and heatmap edge cases", () => {
  const sweep = (series: Sweep["series"], cost: (number | null)[]): Sweep => ({
    driver: "driver scale",
    base_value: 1,
    scales: cost.map((_, i) => 0.5 * (i + 1)),
    series,
    monthly_cost: cost,
  });
  const line = (address: string, top: number) => ({
    address,
    dimension: "network_bps",
    utilisation: [top / 4, top / 2, top],
  });

  it("leaves a gap where cost was not computed instead of drawing $0", () => {
    const spec = toSweep(sweep([line("a", 0.5)], [10, null, 30]), [], palette, view);
    const cost = (spec.option.series as { name: string; data: [number, number | null][] }[]).find(
      (s) => s.name === "Monthly cost",
    );
    expect(cost?.data.map((d) => d[1])).toEqual([10, null, 30]);
    expect(spec.note).toMatch(/Gaps in the cost line/);
    expect(spec.table.rows[1]?.at(-1)).toBe("unknown");
  });

  it("draws no cost line when nothing is priced, and says so", () => {
    const spec = toSweep(sweep([line("a", 0.5)], [null, null, null]), [], palette, view);
    const names = (spec.option.series as { name: string }[]).map((s) => s.name);
    expect(names).not.toContain("Monthly cost");
    expect(spec.note).toMatch(/Nothing in the sweep is priced/);
  });

  it("says when the cost leaves out unpriced resources", () => {
    const s = { ...sweep([line("a", 0.5)], [10, 20, 30]), unpriced: [0, 2, 2] };
    expect(toSweep(s, [], palette, view).note).toMatch(/2 resources are not priced/);
  });

  it("says plainly when there is nothing to draw", () => {
    expect(toSweep(sweep([], [null, null]), [], palette, view).empty).toMatch(/Nothing to draw/);
    expect(toHeatmap(sweep([], [1, 2]), palette, view).empty).toMatch(/nothing to shade/);
    const none = { ...sweep([], []), scales: [] };
    expect(toSweep(none, [], palette, view).empty).toBeDefined();
    expect(toHeatmap(none, palette, view).empty).toBeDefined();
  });

  it("draws only the busiest lines and rows, listing every one in the table", () => {
    const series = Array.from({ length: 20 }, (_, i) => line(`r${String(i)}`, i / 10));
    const swept = toSweep(sweep(series, [1, 2, 3]), [], palette, view);
    const drawn = (swept.option.series as { name: string }[]).filter((s) => s.name.startsWith("r"));
    expect(drawn).toHaveLength(SWEEP_MAX_LINES);
    expect(drawn[0]?.name).toBe("r19 · network");
    expect(swept.table.headers).toHaveLength(22);
    const heat = toHeatmap(sweep(series, [1, 2, 3]), palette, view);
    const rows = (heat.option.yAxis as { data: string[] }).data;
    expect(rows).toHaveLength(HEATMAP_MAX_ROWS);
    expect(rows.at(-1)).toBe("r19 · network"); // busiest on top
    expect(heat.table.rows).toHaveLength(20);
    expect(heat.note).toMatch(/busiest rows/);
  });

  it("scales the utilisation axis to the data, showing 100% once near it", () => {
    const low = toSweep(sweep([line("a", 0.05)], [1, 2, 3]), [], palette, view);
    expect((low.option.yAxis as { max: number }[])[0]?.max).toBe(10);
    const high = toSweep(sweep([line("a", 0.95)], [1, 2, 3]), [], palette, view);
    expect((high.option.yAxis as { max: number }[])[0]?.max).toBeGreaterThanOrEqual(110);
  });

  it("reads multiples of today's load on the axis", () => {
    const spec = toSweep(sweep([line("a", 0.5)], [1, 2, 3]), [], palette, view);
    expect((spec.option.xAxis as { name: string }).name).toBe("multiple of today's load");
    expect(spec.table.rows[0]?.[0]).toBe("0.5×");
  });

  it("patterns heatmap cells by band", () => {
    const heat = toHeatmap(sweep([line("a", 0.95)], [1, 2, 3]), palette, view);
    const data = (
      heat.option.series as { data: { value: number[]; itemStyle?: { decal?: unknown } }[] }[]
    )[0]?.data;
    expect(data?.[0]?.itemStyle).toBeUndefined(); // 24%: low, solid
    expect(data?.[2]?.itemStyle?.decal).toBeDefined(); // 95%: high, patterned
  });
});

describe("other degenerate charts", () => {
  it("sunburst says there is no cost to split when nothing is priced", () => {
    const estimate = {
      ...evaluation.estimate,
      line_items: evaluation.estimate.line_items.map((i) => ({ ...i, monthly: null })),
      coverage: { ...evaluation.estimate.coverage, unpriced: 4 },
    };
    const spec = toSunburst(estimate, palette, graph);
    expect(spec.empty).toMatch(/Nothing in this scenario is priced yet \(4 items/);
  });

  it("waterfall sums small changes into one step and says when nothing changed", () => {
    const other = evaluate({ id: "same" });
    const same = toWaterfall(compareMock(evaluation, other, ["Baseline", "Same"]), palette, graph);
    expect(same.note).toMatch(/No resource's monthly cost changes/);
    const many = {
      base: { scenario_id: "a", name: "A", total_monthly: 100, unpriced: 0 },
      other: { scenario_id: "b", name: "B", total_monthly: 160, unpriced: 0 },
      resources: Array.from({ length: 15 }, (_, i) => ({
        address: `r${String(i)}`,
        cost_delta: 4,
        state_before: null,
        state_after: null,
      })),
    };
    const spec = toWaterfall(many as never, palette, view);
    const categories = (spec.option.xAxis as { data: string[] }).data;
    expect(categories).toContain("Other changes (5)");
    expect(categories).toHaveLength(13);
    expect(spec.table.rows).toHaveLength(17);
  });

  it("time of day without a profile says so", () => {
    const spec = toTimeOfDay(
      { ...evaluation, load: { ...evaluation.load, time_profile: null } },
      palette,
    );
    expect(spec.empty).toMatch(/no time-of-day profile/);
  });

  it("helpers read in plain words", () => {
    expect(dimensionName("object_put_per_s")).toBe("object writes/s");
    expect(dimensionName("custom_thing_per_s")).toBe("custom thing/s");
    expect(listWords(["a"])).toBe("a");
    expect(listWords(["a", "b", "c"])).toBe("a, b and c");
    expect(listWords(["a", "b", "c", "d", "e", "f"], 4)).toBe("a, b, c, d and 2 more");
    expect(bandOfUtilisation(0.6)).toBe("mid");
    expect(bandOfUtilisation(0.91)).toBe("high");
  });
});
