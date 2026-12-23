/* eslint-disable @typescript-eslint/no-deprecated --
 * ECharts types the series option as a union; one member marks label, itemStyle and emphasis
 * as deprecated, so every series literal trips the rule even though the options are current.
 */
/**
 * Pure adapters from API shapes to ECharts options. Each returns the option and a data
 * table with the same numbers, which EChart renders as a visually hidden fallback.
 */
import type { DefaultLabelFormatterCallbackParams as Params, EChartsOption } from "echarts";
import type {
  Bottleneck,
  Comparison,
  Division,
  Estimate,
  Evaluation,
  GraphView,
  ResourceLoad,
  Sweep,
} from "../api/types";
import { costTotal, count, money, percent, signedMoney } from "../format";

export interface ChartPalette {
  ink: string;
  ink2: string;
  ink3: string;
  line: string;
  surface: string;
  bands: { low: string; mid: string; high: string };
  series: string[];
  font: string;
}

export interface DataTable {
  caption: string;
  headers: string[];
  rows: string[][];
}

export interface ChartSpec {
  option: EChartsOption;
  table: DataTable;
  /** Set when there is nothing to draw: the chart shows this sentence instead. */
  empty?: string;
}

/** Sentence for load charts when the evaluation has no load result. */
export const NO_LOAD =
  "No load result for this scenario. Load needs a definition set with drivers and actions.";

type Labels = Pick<GraphView, "resources">;

export function labelOf(view: Labels, address: string): string {
  return view.resources.find((r) => r.address === address)?.label ?? address;
}

const color = (p: ChartPalette, i: number): string => p.series[i % p.series.length] ?? p.ink;

function base(p: ChartPalette): EChartsOption {
  return {
    animationDuration: 240,
    textStyle: { fontFamily: p.font, color: p.ink2, fontSize: 12 },
    tooltip: tooltip(p),
    aria: { enabled: true, decal: { show: true } },
  };
}

const tooltip = (p: ChartPalette) => ({
  backgroundColor: p.surface,
  borderColor: p.line,
  textStyle: { color: p.ink, fontFamily: p.font },
});

const axis = (p: ChartPalette) => ({
  axisLine: { lineStyle: { color: p.line } },
  axisLabel: { color: p.ink3 },
  splitLine: { lineStyle: { color: p.line, type: "dashed" as const } },
});

/**
 * Drivers to actions to resources, in operations per second. Drivers and actions are ink;
 * a resource, and every flow into it, takes the colour of its load band when `bands` is given.
 */
export function toSankey(
  division: Division,
  p: ChartPalette,
  view: Labels,
  bands?: Record<string, "low" | "mid" | "high">,
): ChartSpec {
  const sums = new Map<string, number>();
  const add = (s: string, t: string, v: number) =>
    sums.set(`${s}\u0000${t}`, (sums.get(`${s}\u0000${t}`) ?? 0) + v);
  for (const l of division.links) {
    if (l.driver !== null) add(l.driver, l.action, l.ops_per_second);
    add(l.action, labelOf(view, l.resource), l.ops_per_second);
  }
  const links = [...sums].map(([k, value]) => {
    const [source = "", target = ""] = k.split("\u0000");
    return { source, target, value };
  });
  if (links.length === 0) {
    return {
      option: {},
      empty: NO_LOAD,
      table: { caption: "Operations per second", headers: ["From", "To", "Ops/s"], rows: [] },
    };
  }
  const names = [
    ...division.drivers,
    ...division.actions,
    ...new Set(division.resources.map((r) => labelOf(view, r))),
  ];
  const bandOfLabel = new Map<string, "low" | "mid" | "high">();
  if (bands)
    for (const r of division.resources) {
      const b = bands[r];
      if (b) bandOfLabel.set(labelOf(view, r), b);
    }
  const data = names.map((name, i) => {
    const b = bandOfLabel.get(name);
    return {
      name,
      itemStyle: { color: bands ? (b ? p.bands[b] : p.ink) : color(p, i), borderWidth: 0 },
    };
  });
  const targets = new Set(division.resources.map((r) => labelOf(view, r)));
  const coloured = bands
    ? links.map((l) => {
        const b = bandOfLabel.get(l.target);
        return { ...l, lineStyle: { color: b ? p.bands[b] : p.ink3, opacity: b ? 0.28 : 0.16 } };
      })
    : links;
  return {
    option: {
      ...base(p),
      // Band colours, the printed rates and the table already tell the flows apart.
      ...(bands ? { aria: { enabled: true, decal: { show: false } } } : {}),
      series: [
        {
          type: "sankey",
          data,
          links: coloured,
          nodeGap: 10,
          nodeWidth: 12,
          left: 8,
          right: 120,
          top: 8,
          bottom: 8,
          emphasis: { focus: "adjacency" },
          lineStyle: bands ? { curveness: 0.5 } : { color: "gradient", opacity: 0.35 },
          label: {
            color: p.ink,
            fontSize: 12,
            lineHeight: 15,
            // Drivers and actions put name and rate on two lines, so a label fits between
            // two columns of nodes; the last column has room to the right for one line.
            formatter: (x: Params) =>
              `${x.name}${targets.has(x.name) ? "  " : "\n"}${count(Number(x.value))}/s`,
          },
        },
      ],
    },
    table: {
      caption: "Operations per second from each driver and action to each resource",
      headers: ["From", "To", "Ops/s"],
      rows: links.map((l) => [l.source, l.target, count(l.value)]),
    },
  };
}

/** Utilisation at peak per dimension, one polygon per resource. */
export function toRadar(
  resources: Record<string, ResourceLoad>,
  addresses: string[],
  p: ChartPalette,
  view: Labels,
): ChartSpec {
  const dims = [
    ...new Set(
      addresses.flatMap(
        (a) =>
          resources[a]?.dimensions.filter((d) => d.utilisation !== null).map((d) => d.dimension) ??
          [],
      ),
    ),
  ];
  if (dims.length === 0) {
    return {
      option: {},
      empty: "No resource has a measured capacity under this load yet.",
      table: { caption: "Capacity used at peak per dimension", headers: ["Resource"], rows: [] },
    };
  }
  const peak = Math.max(
    1.2,
    ...addresses.flatMap((a) => resources[a]?.dimensions.map((d) => d.utilisation ?? 0) ?? [0]),
  );
  const max = Math.ceil(peak * 11) / 10;
  const data = addresses.map((a, i) => ({
    name: labelOf(view, a),
    value: dims.map(
      (dim) => resources[a]?.dimensions.find((d) => d.dimension === dim)?.utilisation ?? 0,
    ),
    itemStyle: { color: color(p, i) },
    areaStyle: { opacity: 0.12 },
  }));
  return {
    option: {
      ...base(p),
      legend: { bottom: 0, textStyle: { color: p.ink2 } },
      radar: {
        indicator: dims.map((name) => ({ name, max })),
        radius: "62%",
        axisName: { color: p.ink2 },
        splitLine: { lineStyle: { color: p.line } },
        splitArea: { show: false },
        axisLine: { lineStyle: { color: p.line } },
      },
      series: [{ type: "radar", data, symbolSize: 4 }],
    },
    table: {
      caption: "Capacity used at peak per dimension",
      headers: ["Resource", ...dims],
      rows: data.map((d) => [d.name, ...d.value.map((v) => percent(v))]),
    },
  };
}

interface SunNode {
  name: string;
  value?: number;
  children?: SunNode[];
}

/** Monthly cost by provider, service, resource and component. */
export function toSunburst(estimate: Estimate, p: ChartPalette, view: GraphView): ChartSpec {
  const tree = new Map<string, Map<string, Map<string, SunNode[]>>>();
  const rows: string[][] = [];
  for (const item of estimate.line_items) {
    if (!item.monthly) continue;
    const r = view.resources.find((x) => x.address === item.address);
    const provider = (r?.provider ?? "other").toUpperCase();
    const service = r?.type.replace(/^aws_|^azurerm_|^google_/, "") ?? "other";
    const label = r?.label ?? item.address;
    const byService = tree.get(provider) ?? new Map<string, Map<string, SunNode[]>>();
    const byResource = byService.get(service) ?? new Map<string, SunNode[]>();
    byResource.set(label, [
      ...(byResource.get(label) ?? []),
      { name: item.description, value: item.monthly },
    ]);
    byService.set(service, byResource);
    tree.set(provider, byService);
    rows.push([provider, service, label, item.description, money(item.monthly, { cents: true })]);
  }
  const data: SunNode[] = [...tree].map(([provider, services]) => ({
    name: provider,
    children: [...services].map(([service, res]) => ({
      name: service,
      children: [...res].map(([name, children]) => ({ name, children })),
    })),
  }));
  return {
    option: {
      ...base(p),
      color: p.series,
      series: [
        {
          type: "sunburst",
          data,
          radius: ["12%", "92%"],
          sort: "desc",
          itemStyle: { borderColor: p.surface, borderWidth: 1.5 },
          label: { color: p.ink, fontSize: 11, minAngle: 9 },
          levels: [{}, { label: { rotate: 0 } }, {}, {}, { label: { show: false } }],
        },
      ],
    },
    table: {
      caption: "Monthly cost by provider, service, resource and component",
      headers: ["Provider", "Service", "Resource", "Component", "Monthly"],
      rows,
    },
  };
}

/** Utilisation and monthly cost across the sweep, with saturation points marked. */
export function toSweep(
  sweep: Sweep,
  bottlenecks: Bottleneck[],
  p: ChartPalette,
  view: Labels,
): ChartSpec {
  const xs = sweep.scales.map((s) => s * sweep.base_value);
  const lines = sweep.series.map((s, i) => {
    const b = bottlenecks.find((x) => x.address === s.address && x.dimension === s.dimension);
    const sat = b?.saturation_scale ?? null;
    const name = `${labelOf(view, s.address)} ${s.dimension}`;
    return {
      type: "line" as const,
      name,
      showSymbol: false,
      smooth: false,
      data: xs.map((x, j) => [x, Math.min(300, (s.utilisation[j] ?? 0) * 100)]),
      lineStyle: { width: 2, color: color(p, i) },
      itemStyle: { color: color(p, i) },
      ...(sat !== null && sat <= (sweep.scales.at(-1) ?? 0)
        ? {
            markPoint: {
              symbol: "circle",
              symbolSize: 9,
              label: {
                show: true,
                position: "bottom" as const,
                color: p.ink,
                formatter: count(sat * sweep.base_value),
              },
              data: [
                { coord: [sat * sweep.base_value, 100] as [number, number], name: "saturates" },
              ],
            },
          }
        : {}),
    };
  });
  const cost = {
    type: "line" as const,
    name: "Monthly cost",
    yAxisIndex: 1,
    showSymbol: false,
    data: xs.map((x, j) => [x, sweep.monthly_cost[j] ?? 0]),
    lineStyle: { width: 1.5, type: "dashed" as const, color: p.ink3 },
    itemStyle: { color: p.ink3 },
    markLine: {
      symbol: "none",
      silent: true,
      lineStyle: { color: p.ink3, type: "dotted" as const },
      label: { formatter: `now: ${count(sweep.base_value)}`, color: p.ink2 },
      data: [{ xAxis: sweep.base_value }],
    },
  };
  return {
    option: {
      ...base(p),
      // One scrolling row, so the legend never runs into the axis name.
      legend: { type: "scroll", bottom: 0, textStyle: { color: p.ink2 } },
      grid: { left: 48, right: 56, top: 16, bottom: 64 },
      tooltip: { ...tooltip(p), trigger: "axis" },
      xAxis: { type: "value", name: sweep.driver, nameLocation: "middle", nameGap: 26, ...axis(p) },
      yAxis: [
        {
          type: "value",
          max: 300,
          axisLabel: { color: p.ink3, formatter: "{value}%" },
          splitLine: axis(p).splitLine,
        },
        {
          type: "value",
          axisLabel: { color: p.ink3, formatter: (v: number) => money(v) },
          splitLine: { show: false },
        },
      ],
      series: [
        ...lines,
        {
          type: "line",
          name: "100% capacity",
          data: [],
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: p.bands.high, type: "dashed" },
            label: { show: false },
            data: [{ yAxis: 100 }],
          },
        },
        cost,
      ],
    },
    table: {
      caption: `Utilisation and monthly cost as ${sweep.driver} grow`,
      headers: [sweep.driver, ...lines.map((l) => l.name), "Monthly cost"],
      rows: xs.map((x, j) => [
        count(x),
        ...sweep.series.map((s) => percent(s.utilisation[j] ?? 0)),
        money(sweep.monthly_cost[j] ?? 0),
      ]),
    },
  };
}

/** Resources against load levels; every cell is labelled with its percentage. */
export function toHeatmap(sweep: Sweep, p: ChartPalette, view: Labels): ChartSpec {
  const levels = sweep.scales.map((s) => count(s * sweep.base_value));
  const names = sweep.series.map((s) => `${labelOf(view, s.address)} ${s.dimension}`);
  const data = sweep.series.flatMap((s, y) =>
    sweep.scales.map((_, x) => [x, y, Math.round((s.utilisation[x] ?? 0) * 100)]),
  );
  return {
    option: {
      ...base(p),
      grid: { left: 140, right: 16, top: 8, bottom: 72 },
      xAxis: {
        type: "category",
        data: levels,
        name: sweep.driver,
        nameLocation: "middle",
        nameGap: 28,
        ...axis(p),
        splitLine: { show: false },
      },
      yAxis: { type: "category", data: names, ...axis(p), splitLine: { show: false } },
      visualMap: {
        type: "piecewise",
        orient: "horizontal",
        left: "center",
        bottom: 0,
        textStyle: { color: p.ink2 },
        pieces: [
          { lt: 60, label: "Under 60%", color: p.bands.low },
          { gte: 60, lte: 90, label: "60 to 90%", color: p.bands.mid },
          { gt: 90, label: "Over 90%", color: p.bands.high },
        ],
      },
      series: [
        {
          type: "heatmap",
          data,
          label: {
            show: true,
            color: p.surface,
            fontSize: 10,
            formatter: (x: Params) => (Array.isArray(x.value) ? String(x.value[2] ?? "") : ""),
          },
          itemStyle: { borderColor: p.surface, borderWidth: 1 },
        },
      ],
    },
    table: {
      caption: "Utilisation at each load level",
      headers: ["Resource", ...levels],
      rows: sweep.series.map((s, i) => [names[i] ?? "", ...s.utilisation.map((u) => percent(u))]),
    },
  };
}

/** Baseline total, each resource's change, scenario total. */
export function toWaterfall(c: Comparison, p: ChartPalette, view: Labels): ChartSpec {
  const deltas = [...c.resources]
    .filter((d) => Math.abs(d.cost_delta) >= 0.5)
    .sort((a, b) => Math.abs(b.cost_delta) - Math.abs(a.cost_delta));
  const categories = [c.base.name, ...deltas.map((d) => labelOf(view, d.address)), c.other.name];
  const helper: number[] = [0];
  const visible: { value: number; itemStyle: { color: string } }[] = [
    { value: c.base.total_monthly, itemStyle: { color: p.ink3 } },
  ];
  let running = c.base.total_monthly;
  for (const d of deltas) {
    const next = running + d.cost_delta;
    helper.push(Math.min(running, next));
    visible.push({
      value: Math.abs(d.cost_delta),
      itemStyle: { color: d.cost_delta > 0 ? p.bands.high : p.bands.low },
    });
    running = next;
  }
  helper.push(0);
  visible.push({ value: c.other.total_monthly, itemStyle: { color: p.series[0] ?? p.ink } });
  return {
    option: {
      ...base(p),
      grid: { left: 56, right: 16, top: 24, bottom: 48 },
      xAxis: { type: "category", data: categories, ...axis(p), splitLine: { show: false } },
      yAxis: {
        type: "value",
        axisLabel: { color: p.ink3, formatter: (v: number) => money(v) },
        splitLine: axis(p).splitLine,
      },
      series: [
        {
          type: "bar",
          stack: "w",
          data: helper,
          itemStyle: { color: "transparent" },
          silent: true,
          tooltip: { show: false },
        },
        {
          type: "bar",
          stack: "w",
          data: visible,
          barMaxWidth: 36,
          label: {
            show: true,
            position: "top",
            color: p.ink,
            formatter: (x: Params) =>
              x.dataIndex === 0
                ? costTotal(c.base.total_monthly, c.base.unpriced).text
                : x.dataIndex === visible.length - 1
                  ? costTotal(c.other.total_monthly, c.other.unpriced).text
                  : signedMoney(deltas[x.dataIndex - 1]?.cost_delta ?? 0),
          },
        },
      ],
    },
    table: {
      caption: `Monthly cost from ${c.base.name} to ${c.other.name}`,
      headers: ["Step", "Monthly"],
      rows: [
        [c.base.name, costTotal(c.base.total_monthly, c.base.unpriced).text],
        ...deltas.map((d) => [labelOf(view, d.address), signedMoney(d.cost_delta)]),
        [c.other.name, costTotal(c.other.total_monthly, c.other.unpriced).text],
      ],
    },
  };
}

/** Requests per second across a day, from the scenario's time profile. */
export function toTimeOfDay(evaluation: Evaluation, p: ChartPalette): ChartSpec {
  const profile = evaluation.load.time_profile ?? [];
  // The profile multiplies average load hour by hour.
  const averageRate = Object.values(evaluation.load.actions).reduce((s, v) => s + v, 0);
  const hours = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, "0")}:00`);
  const data = hours.map((_, h) =>
    Math.round((profile.find((x) => x.hour === h)?.factor ?? 0) * averageRate),
  );
  return {
    option: {
      ...base(p),
      grid: { left: 56, right: 16, top: 16, bottom: 40 },
      tooltip: { ...tooltip(p), trigger: "axis" },
      xAxis: { type: "category", data: hours, ...axis(p), splitLine: { show: false } },
      yAxis: { type: "value", name: "actions/s", ...axis(p) },
      series: [{ type: "bar", data, itemStyle: { color: color(p, 0) }, barMaxWidth: 14 }],
    },
    table: {
      caption: "Actions per second by hour of day",
      headers: ["Hour", "Actions/s"],
      rows: hours.map((h, i) => [h, count(data[i] ?? 0)]),
    },
  };
}
