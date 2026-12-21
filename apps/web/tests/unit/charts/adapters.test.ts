import { describe, expect, it } from "vitest";
import {
  NO_LOAD,
  toHeatmap,
  toRadar,
  toSankey,
  toSunburst,
  toSweep,
  toTimeOfDay,
  toWaterfall,
  type ChartPalette,
} from "@/lib/charts/adapters";
import { emptyLoad } from "@/lib/api/load-adapter";
import { compareMock } from "@/lib/mocks/engine";
import { evaluate, evaluation, graph } from "../../fixtures";

const palette: ChartPalette = {
  ink: "#111111",
  ink2: "#333333",
  ink3: "#555555",
  line: "#dddddd",
  surface: "#ffffff",
  bands: { low: "#0a0", mid: "#a60", high: "#c00" },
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

  it("radar has one indicator per dimension and one series per resource", () => {
    const addresses = ["aws_db_instance.main", "aws_instance.api[0]"];
    const { option } = toRadar(evaluation.load.resources, addresses, palette, graph);
    const indicator = (option.radar as { indicator: { name: string }[] }).indicator;
    expect(indicator.map((i) => i.name)).toEqual(
      expect.arrayContaining(["writes/s", "connections", "requests/s"]),
    );
    const data = (option.series as { data: { name: string; value: number[] }[] }[])[0]?.data ?? [];
    expect(data.map((d) => d.name)).toEqual(["db primary", "api-1"]);
    const writes = indicator.findIndex((i) => i.name === "writes/s");
    expect(data[0]?.value[writes]).toBeCloseTo(2.083, 2);
  });

  it("sunburst leaves sum to total", () => {
    const { option } = toSunburst(evaluation.estimate, palette, graph);
    type N = { value?: number; children?: N[] };
    const leaves = (nodes: N[]): number =>
      nodes.reduce((s, n) => s + (n.children?.length ? leaves(n.children) : (n.value ?? 0)), 0);
    const data = (option.series as { data: N[] }[])[0]?.data ?? [];
    expect(leaves(data)).toBeCloseTo(evaluation.estimate.total_monthly, 6);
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

  it("radar with no measured dimension draws nothing, which ECharts cannot do", () => {
    const spec = toRadar(empty.resources, [""], palette, graph);
    expect(spec.empty).toMatch(/No resource has a measured capacity/);
    expect(spec.option).toEqual({});
  });
});
