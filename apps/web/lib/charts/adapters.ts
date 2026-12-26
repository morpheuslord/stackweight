/* eslint-disable @typescript-eslint/no-deprecated --
 * ECharts types the series option as a union; one member marks label, itemStyle and emphasis
 * as deprecated, so every series literal trips the rule even though the options are current.
 */
/**
 * Pure adapters from API shapes to ECharts options. Each returns the option and a data
 * table with the same numbers, which EChart renders as a visually hidden fallback.
 */
import { providerLabel, shortType } from "../providers";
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
import { withoutPrice } from "../coverage";
import { costTotal, count, money, moneyCompact, percent, signedMoney } from "../format";

export interface ChartPalette {
  ink: string;
  ink2: string;
  ink3: string;
  line: string;
  surface: string;
  bands: { low: string; mid: string; high: string };
  /** Stroke colour of the band patterns drawn over a band fill. */
  hatch: string;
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
  /** A plain sentence under the chart: what it leaves out, or what it cannot assess. */
  note?: string;
  /** Height in pixels the chart needs to keep every label apart, when more than given. */
  minHeight?: number;
}

/** Sentence for load charts when the evaluation has no load result. */
export const NO_LOAD =
  "No load result for this scenario. Load needs a definition set with drivers and actions.";

type Labels = Pick<GraphView, "resources">;

export function labelOf(view: Labels, address: string): string {
  return view.resources.find((r) => r.address === address)?.label ?? address;
}

const color = (p: ChartPalette, i: number): string => p.series[i % p.series.length] ?? p.ink;

type BandName = "low" | "mid" | "high";

/** Band of a peak utilisation, as the diagram's load lens draws it. */
export function bandOfUtilisation(u: number): BandName {
  if (u < 0.6) return "low";
  if (u <= 0.9) return "mid";
  return "high";
}

/**
 * The second signal next to the band colour, as ECharts decals: low is solid, mid a single
 * hatch, high a dense grid, the same order as the diagram's solid, hatch and cross-hatch.
 */
export function bandDecal(p: ChartPalette, band: BandName) {
  if (band === "low") return undefined;
  if (band === "mid") {
    // Continuous rects along one axis draw diagonal stripes.
    return {
      color: p.hatch,
      symbol: "rect",
      symbolSize: 1,
      dashArrayX: [1, 0],
      dashArrayY: [1.5, 3],
      rotation: -Math.PI / 4,
    };
  }
  return {
    color: p.hatch,
    symbol: "rect",
    symbolSize: 1,
    dashArrayX: [
      [1.5, 2],
      [0, 1.5, 1.5, 0.5],
    ],
    dashArrayY: [1.5, 2],
    rotation: Math.PI / 4,
  };
}

const DIMENSION_WORDS: Record<string, string> = {
  api_request_per_s: "requests/s",
  db_read_per_s: "DB reads/s",
  db_write_per_s: "DB writes/s",
  cache_read_per_s: "cache reads/s",
  cache_write_per_s: "cache writes/s",
  object_put_per_s: "object writes/s",
  object_get_per_s: "object reads/s",
  queue_message_per_s: "queue messages/s",
  function_invocation_per_s: "function calls/s",
  function_ms_per_s: "function time",
  push_notification_per_s: "push notifications/s",
  log_bytes_per_s: "log bytes/s",
  network_bps: "network",
  cpu_ms_per_s: "CPU",
  memory_mb: "memory",
  connections: "connections",
  storage_bytes: "storage growth",
  service_call_per_s: "service calls/s",
  scan_bytes_per_s: "bytes queried/s",
  pods: "pods",
  nodes: "nodes",
};

/** Plain words for a capacity dimension: "object_put_per_s" reads "object writes/s". */
export function dimensionName(dimension: string): string {
  return (
    DIMENSION_WORDS[dimension] ??
    dimension
      .replace(/_per_s$/, "/s")
      .replaceAll("_", " ")
      .trim()
  );
}

/** Approximate width in pixels of `text` at 12 px in the interface font. */
export function textWidth(text: string, size = 12): number {
  return Math.ceil(text.length * size * 0.58);
}

/** `text` cut to `max` characters with an ellipsis; the full text belongs in a tooltip. */
export function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, Math.max(1, max - 1))}…`;
}

/** A list in plain words: "a", "a and b", "a, b and c", or "a, b and 3 more". */
export function listWords(items: string[], shown = 4): string {
  if (items.length <= 1) return items.join("");
  if (items.length <= shown) return `${items.slice(0, -1).join(", ")} and ${items.at(-1) ?? ""}`;
  return `${items.slice(0, shown).join(", ")} and ${String(items.length - shown)} more`;
}

function base(p: ChartPalette): EChartsOption {
  return {
    animationDuration: 240,
    textStyle: { fontFamily: p.font, color: p.ink2, fontSize: 12 },
    tooltip: tooltip(p),
    aria: { enabled: true, decal: { show: true } },
  };
}

/** What a tooltip formatter gets: one item, or every item on the axis. */
type TipParams = Params | Params[];
const firstOf = (x: TipParams): Params | undefined => (Array.isArray(x) ? x[0] : x);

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

/** Gap between two nodes of a column: room for one 15 px label line between them. */
export const SANKEY_NODE_GAP = 16;
const SANKEY_MAX_LABEL = 22;
const SANKEY_INNER_LABEL = 220;
const SANKEY_MAX_RIGHT = 220;

/**
 * Drivers to actions to resources, in operations per second. Drivers and actions are ink;
 * a resource, and every flow into it, takes the colour of its load band when `bands` is given.
 *
 * Labels sit on one line ("name  rate"), and every node is at least one label line from the
 * next in its column, so labels never draw over each other; the chart asks for more height
 * (`minHeight`) when a column holds many nodes. Long names are cut with an ellipsis and the
 * tooltip gives them whole. The right margin fits the longest resource label, so no rate is
 * clipped.
 */
export function toSankey(
  division: Division,
  p: ChartPalette,
  view: Labels,
  bands?: Record<string, "low" | "mid" | "high">,
  width = 0,
): ChartSpec {
  const sums = new Map<string, number>();
  const add = (s: string, t: string, v: number) =>
    sums.set(`${s}\u0000${t}`, (sums.get(`${s}\u0000${t}`) ?? 0) + v);
  for (const l of division.links) {
    if (l.driver !== null) add(l.driver, l.action, l.ops_per_second);
    add(l.action, labelOf(view, l.resource), l.ops_per_second);
  }
  const links = [...sums]
    .map(([k, value]) => {
      const [source = "", target = ""] = k.split("\u0000");
      return { source, target, value };
    })
    .filter((l) => l.value > 0 && l.source !== l.target);
  if (links.length === 0) {
    return {
      option: {},
      empty: NO_LOAD,
      table: { caption: "Operations per second", headers: ["From", "To", "Ops/s"], rows: [] },
    };
  }
  const used = new Set(links.flatMap((l) => [l.source, l.target]));
  const names = [
    ...new Set([
      ...division.drivers,
      ...division.actions,
      ...division.resources.map((r) => labelOf(view, r)),
    ]),
  ].filter((n) => used.has(n));
  const bandOfLabel = new Map<string, "low" | "mid" | "high">();
  if (bands)
    for (const r of division.resources) {
      const b = bands[r];
      if (b) bandOfLabel.set(labelOf(view, r), b);
    }
  const targets = new Set(division.resources.map((r) => labelOf(view, r)));
  // A node's rate is what flows through it: the larger of what comes in and what goes out.
  const into = new Map<string, number>();
  const outOf = new Map<string, number>();
  for (const l of links) {
    into.set(l.target, (into.get(l.target) ?? 0) + l.value);
    outOf.set(l.source, (outOf.get(l.source) ?? 0) + l.value);
  }
  const valueOf = (name: string) => Math.max(into.get(name) ?? 0, outOf.get(name) ?? 0);
  const rightText = (name: string) =>
    `${truncate(name, SANKEY_MAX_LABEL)}  ${count(valueOf(name))}/s`;
  const rightWidth = Math.min(
    SANKEY_MAX_RIGHT,
    Math.max(72, ...names.filter((n) => targets.has(n)).map((n) => textWidth(rightText(n)) + 12)),
  );
  // Columns of nodes, for the room a driver's or action's label has before the next column.
  const columns = [
    names.filter((n) => division.drivers.includes(n)).length,
    names.filter((n) => division.actions.includes(n)).length,
    names.filter((n) => targets.has(n)).length,
  ];
  const gaps = Math.max(1, columns.filter((c) => c > 0).length - 1);
  const innerRoom =
    width > 0 ? Math.max(48, (width - 8 - rightWidth - 12) / gaps - 12 - 10) : SANKEY_INNER_LABEL;
  const innerChars = Math.max(6, Math.floor(innerRoom / textWidth("x")));
  // A driver's or action's label sits over the flows to the next column: its name, cut to
  // the room there, and its rate when that fits too.
  const innerText = (name: string) => {
    const full = `${name}  ${count(valueOf(name))}/s`;
    return full.length <= innerChars ? full : truncate(name, innerChars);
  };
  const labelText = (name: string) => (targets.has(name) ? rightText(name) : innerText(name));
  const data = names.map((name, i) => {
    const b = bandOfLabel.get(name);
    return {
      name,
      itemStyle: { color: bands ? (b ? p.bands[b] : p.ink) : color(p, i), borderWidth: 0 },
      // A resource's label has the right margin; a driver's or action's has the room before
      // the next column.
      ...(targets.has(name) ? {} : { label: { width: Math.round(innerRoom) } }),
    };
  });
  const coloured = bands
    ? links.map((l) => {
        const b = bandOfLabel.get(l.target);
        return { ...l, lineStyle: { color: b ? p.bands[b] : p.ink3, opacity: b ? 0.28 : 0.16 } };
      })
    : links;
  // Nodes in the busiest column, for the height that keeps a label line between neighbours.
  const tallest = Math.max(...columns);
  return {
    minHeight: tallest * (SANKEY_NODE_GAP + 6) + 24,
    option: {
      ...base(p),
      // Band colours, the printed rates and the table already tell the flows apart.
      ...(bands ? { aria: { enabled: true, decal: { show: false } } } : {}),
      tooltip: {
        ...tooltip(p),
        trigger: "item",
        formatter: (tip: TipParams) => {
          const x = firstOf(tip);
          if (!x) return "";
          const d = x.data as { source?: string; target?: string; value?: number };
          if (x.dataType === "edge" && d.source !== undefined)
            return `${d.source} → ${d.target ?? ""}: ${count(Number(d.value))}/s`;
          return `${x.name}: ${count(valueOf(x.name))}/s`;
        },
      },
      series: [
        {
          type: "sankey",
          data,
          links: coloured,
          nodeGap: SANKEY_NODE_GAP,
          nodeWidth: 12,
          nodeAlign: "justify",
          layoutIterations: 64,
          left: 8,
          right: rightWidth,
          top: 12,
          bottom: 12,
          draggable: false,
          emphasis: { focus: "adjacency" },
          lineStyle: bands ? { curveness: 0.5 } : { color: "gradient", opacity: 0.35 },
          labelLayout: { hideOverlap: true },
          label: {
            color: p.ink,
            fontSize: 12,
            lineHeight: 15,
            textBorderColor: p.surface,
            textBorderWidth: 3,
            width: rightWidth - 8,
            overflow: "truncate",
            ellipsis: "…",
            formatter: (x: Params) => labelText(x.name),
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

/** The most bars the capacity chart draws; the table lists every pair. */
export const CAPACITY_MAX_BARS = 14;
/** The most resources a capacity radar draws before it switches to bars. */
const RADAR_MAX_RESOURCES = 5;
const BAR_ROW = 22;

interface CapacityPair {
  address: string;
  label: string;
  dimension: string;
  utilisation: number;
}

/**
 * Which resources have no capacity figure to compare their load with, in plain words, or
 * undefined when every loaded dimension has one.
 */
export function unassessedNote(
  resources: Record<string, ResourceLoad>,
  view: Labels,
): string | undefined {
  const missing = Object.values(resources)
    .map((r) => ({
      label: labelOf(view, r.address),
      dims: r.dimensions
        .filter((d) => d.utilisation === null)
        .map((d) => dimensionName(d.dimension)),
    }))
    .filter((r) => r.dims.length > 0)
    .sort((a, b) => a.label.localeCompare(b.label));
  if (missing.length === 0) return undefined;
  const items = missing.map((r) => `${r.label} (${listWords(r.dims, 3)})`);
  return `No capacity figure, so not assessed: ${listWords(items, 6)}. Add a benchmark to assess them.`;
}

/**
 * Capacity used at peak for every resource and dimension with a capacity figure.
 *
 * A radar needs three axes or more to enclose an area, and stays readable for a few
 * resources only; otherwise the chart is horizontal bars, one per resource and dimension,
 * busiest first, coloured and patterned by load band with the percentage printed. The note
 * names the resources that have no capacity figure, so they cannot be assessed.
 */
export function toCapacity(
  resources: Record<string, ResourceLoad>,
  p: ChartPalette,
  view: Labels,
): ChartSpec {
  const pairs: CapacityPair[] = Object.values(resources).flatMap((r) =>
    r.dimensions.flatMap((d) =>
      d.utilisation === null || d.capacity === null
        ? []
        : [
            {
              address: r.address,
              label: labelOf(view, r.address),
              dimension: d.dimension,
              utilisation: d.utilisation,
            },
          ],
    ),
  );
  const note = unassessedNote(resources, view);
  const headers = ["Resource", "Dimension", "Capacity used at peak"];
  if (pairs.length === 0) {
    return {
      option: {},
      empty:
        Object.keys(resources).length === 0
          ? NO_LOAD
          : "No resource under load has a capacity figure, so none can be assessed. Add a benchmark for them.",
      ...(note ? { note } : {}),
      table: { caption: "Capacity used at peak per dimension", headers, rows: [] },
    };
  }
  pairs.sort(
    (a, b) =>
      b.utilisation - a.utilisation ||
      a.label.localeCompare(b.label) ||
      a.dimension.localeCompare(b.dimension),
  );
  const table: DataTable = {
    caption: "Capacity used at peak per resource and dimension",
    headers,
    rows: pairs.map((x) => [x.label, dimensionName(x.dimension), percent(x.utilisation)]),
  };
  const dims = [...new Set(pairs.map((x) => x.dimension))];
  const addresses = [...new Set(pairs.map((x) => x.address))];
  if (dims.length >= 3 && addresses.length <= RADAR_MAX_RESOURCES) {
    return { ...radar(resources, addresses, dims, p, view), table, ...(note ? { note } : {}) };
  }
  const shown = pairs.slice(0, CAPACITY_MAX_BARS);
  const rest = pairs.length - shown.length;
  const peak = Math.max(1, ...shown.map((x) => x.utilisation));
  const max = Math.round(Math.min(3, Math.ceil(peak * 11) / 10) * 100);
  const rows = [...shown].reverse(); // ECharts draws the first category at the bottom.
  const name = (x: CapacityPair) => `${x.label} · ${dimensionName(x.dimension)}`;
  const longest = Math.max(...rows.map((x) => textWidth(truncate(name(x), 34), 11)));
  const notes = [
    rest > 0
      ? `Showing the ${String(shown.length)} busiest of ${String(pairs.length)}; the table lists all.`
      : null,
    note ?? null,
  ].filter((x): x is string => x !== null);
  return {
    minHeight: rows.length * BAR_ROW + 56,
    ...(notes.length ? { note: notes.join(" ") } : {}),
    option: {
      ...base(p),
      // Each bar carries its band's pattern; the automatic decals would hide it.
      aria: { enabled: true, decal: { show: false } },
      grid: { left: Math.min(240, longest + 16), right: 48, top: 22, bottom: 28 },
      tooltip: {
        ...tooltip(p),
        trigger: "item",
        formatter: (tip: TipParams) => {
          const row = rows[firstOf(tip)?.dataIndex ?? -1];
          return row ? `${name(row)}: ${percent(row.utilisation)} of capacity at peak` : "";
        },
      },
      xAxis: {
        type: "value",
        max,
        ...axis(p),
        axisLabel: { color: p.ink3, formatter: "{value}%" },
      },
      yAxis: {
        type: "category",
        data: rows.map(name),
        ...axis(p),
        splitLine: { show: false },
        axisLabel: {
          color: p.ink2,
          fontSize: 11,
          width: Math.min(224, longest),
          overflow: "truncate",
          ellipsis: "…",
        },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 14,
          data: rows.map((x) => {
            const band = bandOfUtilisation(x.utilisation);
            const decal = bandDecal(p, band);
            return {
              value: Math.min(max, x.utilisation * 100),
              itemStyle: { color: p.bands[band], ...(decal ? { decal } : {}) },
            };
          }),
          label: {
            show: true,
            position: "right",
            color: p.ink,
            fontSize: 11,
            formatter: (x: Params) => percent(rows[x.dataIndex]?.utilisation),
          },
          markLine: {
            symbol: "none",
            silent: true,
            lineStyle: { color: p.ink3, type: "dashed" },
            label: { formatter: "100%", color: p.ink2, position: "end" },
            data: [{ xAxis: 100 }],
          },
        },
      ],
    },
    table,
  };
}

function radar(
  resources: Record<string, ResourceLoad>,
  addresses: string[],
  dims: string[],
  p: ChartPalette,
  view: Labels,
): Pick<ChartSpec, "option"> {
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
    lineStyle: { width: 2, color: color(p, i) },
    areaStyle: { opacity: 0.12 },
  }));
  return {
    option: {
      ...base(p),
      legend: { type: "scroll", bottom: 0, textStyle: { color: p.ink2 } },
      radar: {
        indicator: dims.map((dim) => ({ name: dimensionName(dim), max })),
        radius: "60%",
        center: ["50%", "48%"],
        axisName: { color: p.ink2, fontSize: 11 },
        splitLine: { lineStyle: { color: p.line } },
        splitArea: { show: false },
        axisLine: { lineStyle: { color: p.line } },
      },
      series: [{ type: "radar", data, symbolSize: 5 }],
    },
  };
}

/** Label widths of the provider, service and resource rings at the sunburst's height. */
const SUN_RING = [44, 60, 72] as const;
const SUN_HEIGHT = 380;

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
    if (!item.monthly || item.monthly <= 0) continue;
    const r = view.resources.find((x) => x.address === item.address);
    const provider = r ? providerLabel(r.provider) : "Other";
    const service = r ? shortType(r.type) : "other";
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
  const missing = withoutPrice(estimate.coverage);
  const table: DataTable = {
    caption: "Monthly cost by provider, service, resource and component",
    headers: ["Provider", "Service", "Resource", "Component", "Monthly"],
    rows,
  };
  if (rows.length === 0) {
    return {
      option: {},
      empty:
        missing > 0
          ? `Nothing in this scenario is priced yet (${String(missing)} ${missing === 1 ? "item" : "items"} without a price), so there is no cost to split.`
          : "Nothing in this scenario costs money, so there is no cost to split.",
      table,
    };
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
      // The rings and the printed names tell the parts apart; dots would hide the names.
      aria: { enabled: true, decal: { show: false } },
      color: [p.ink],
      series: [
        {
          type: "sunburst",
          data,
          radius: ["0%", "94%"],
          sort: "desc",
          nodeClick: false,
          itemStyle: { borderColor: p.surface, borderWidth: 1.5 },
          labelLayout: { hideOverlap: true },
          label: { fontSize: 11, minAngle: 12, overflow: "truncate", ellipsis: "…" },
          // Darkest at the centre, lighter outwards; each ring's names fit its width.
          levels: [
            {},
            {
              r0: "0%",
              r: "18%",
              itemStyle: { opacity: 1 },
              label: { rotate: 0, color: p.surface, width: SUN_RING[0] },
            },
            {
              r0: "18%",
              r: "48%",
              itemStyle: { opacity: 0.78 },
              label: { color: p.surface, width: SUN_RING[1] },
            },
            {
              r0: "48%",
              r: "84%",
              itemStyle: { opacity: 0.4 },
              label: { color: p.ink, width: SUN_RING[2] },
            },
            { r0: "84%", r: "94%", itemStyle: { opacity: 0.2 }, label: { show: false } },
          ],
        },
      ],
      tooltip: {
        ...tooltip(p),
        formatter: (tip: TipParams) => {
          const x = firstOf(tip);
          return x ? `${x.name}: ${money(Number(x.value), { cents: true })} a month` : "";
        },
      },
    },
    minHeight: SUN_HEIGHT,
    ...(missing > 0
      ? {
          note: `${String(missing)} ${missing === 1 ? "item has" : "items have"} no price and ${missing === 1 ? "is" : "are"} not in the rings.`,
        }
      : {}),
    table,
  };
}

/** The most utilisation lines the sweep chart draws; the table lists every one. */
export const SWEEP_MAX_LINES = 8;
/** The most rows the heatmap draws; the table lists every one. */
export const HEATMAP_MAX_ROWS = 12;

const seriesName = (view: Labels, s: Sweep["series"][number]) =>
  `${labelOf(view, s.address)} · ${dimensionName(s.dimension)}`;

/** The sweep's series, busiest first (by the highest utilisation across the sweep). */
function busiest(sweep: Sweep): Sweep["series"] {
  const top = (s: Sweep["series"][number]) => Math.max(0, ...s.utilisation);
  return [...sweep.series].sort(
    (a, b) =>
      top(b) - top(a) ||
      a.address.localeCompare(b.address) ||
      a.dimension.localeCompare(b.dimension),
  );
}

/** A round axis maximum a little above `value`: 10, 20, 50, 100, 150, 200, 300. */
function niceMax(value: number): number {
  for (const step of [10, 20, 30, 50, 80, 100, 120, 150, 200, 250, 300])
    if (value <= step) return step;
  return 300;
}

/** "Showing the N busiest of M" when lines or rows were left out. */
function shownNote(shown: number, total: number, what: string): string | null {
  return shown < total
    ? `Showing the ${String(shown)} busiest ${what} of ${String(total)}; the table lists all.`
    : null;
}

/** Sentence for a sweep with no point in it yet. */
export const NO_SWEEP_POINTS = "The sweep has no points yet.";

/**
 * Utilisation and monthly cost across the sweep, with saturation points marked. The busiest
 * lines are drawn (the table lists all); a cost that was not computed at a scale leaves a gap
 * rather than reading $0.
 */
export function toSweep(
  sweep: Sweep,
  bottlenecks: Bottleneck[],
  p: ChartPalette,
  view: Labels,
): ChartSpec {
  const xs = sweep.scales.map((s) => s * sweep.base_value);
  const all = busiest(sweep);
  const shown = all.slice(0, SWEEP_MAX_LINES);
  const costs = sweep.monthly_cost.map((c) => (c === null || !Number.isFinite(c) ? null : c));
  const priced = costs.some((c) => c !== null);
  const missing = Math.max(0, ...(sweep.unpriced ?? []));
  // The server's sweep is in multiples of today's drivers; the mock names its driver.
  const multiple = sweep.driver === "driver scale" && sweep.base_value === 1;
  const xLabel = (v: number) => (multiple ? `${count(v)}×` : count(v));
  const headers = [sweep.driver, ...all.map((s) => seriesName(view, s)), "Monthly cost"];
  const table: DataTable = {
    caption: `Utilisation and monthly cost as ${sweep.driver} grow`,
    headers,
    rows: xs.map((x, j) => [
      xLabel(x),
      ...all.map((s) => percent(s.utilisation[j] ?? 0)),
      money(costs[j] ?? null),
    ]),
  };
  if (xs.length === 0) return { option: {}, empty: NO_SWEEP_POINTS, table };
  if (all.length === 0 && !priced) {
    return {
      option: {},
      empty:
        "Nothing to draw: no resource under load has a capacity figure, and nothing in the sweep is priced.",
      table,
    };
  }
  const observed = Math.max(0, ...shown.flatMap((s) => s.utilisation.map((u) => u * 100)));
  const yMax = niceMax(observed >= 80 ? Math.max(observed * 1.1, 110) : observed * 1.15);
  const lines = shown.map((s, i) => {
    const b = bottlenecks.find((x) => x.address === s.address && x.dimension === s.dimension);
    const sat = b?.saturation_scale ?? null;
    const visible =
      sat !== null && sat >= (sweep.scales[0] ?? 0) && sat <= (sweep.scales.at(-1) ?? 0);
    return {
      type: "line" as const,
      name: seriesName(view, s),
      showSymbol: xs.length <= 6,
      smooth: false,
      data: xs.map((x, j) => [x, Math.min(yMax, (s.utilisation[j] ?? 0) * 100)]),
      lineStyle: { width: 2, color: color(p, i) },
      itemStyle: { color: color(p, i) },
      ...(visible && yMax >= 100
        ? {
            markPoint: {
              symbol: "circle",
              symbolSize: 9,
              label: {
                show: i < 3,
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
    showSymbol: xs.length <= 6,
    connectNulls: false,
    data: xs.map((x, j) => [x, costs[j] ?? null]),
    lineStyle: { width: 1.5, type: "dashed" as const, color: p.ink3 },
    itemStyle: { color: p.ink3 },
    markLine: {
      symbol: "none",
      silent: true,
      lineStyle: { color: p.ink3, type: "dotted" as const },
      label: { formatter: `now: ${xLabel(sweep.base_value)}`, color: p.ink2 },
      data: [{ xAxis: sweep.base_value }],
    },
  };
  const notes = [
    shownNote(shown.length, all.length, "lines"),
    all.length === 0
      ? "No resource under load has a capacity figure, so only the cost is drawn."
      : null,
    priced ? null : "Nothing in the sweep is priced, so there is no cost line.",
    priced && costs.some((c) => c === null)
      ? "Gaps in the cost line are scales without a price."
      : null,
    priced && missing > 0
      ? `The cost is partial: ${String(missing)} ${missing === 1 ? "resource is" : "resources are"} not priced.`
      : null,
  ].filter((x): x is string => x !== null);
  return {
    ...(notes.length ? { note: notes.join(" ") } : {}),
    option: {
      ...base(p),
      // One scrolling row, so the legend never runs into the axis name.
      legend: { type: "scroll", bottom: 0, textStyle: { color: p.ink2 } },
      grid: { left: 48, right: priced ? 64 : 24, top: 20, bottom: 64 },
      tooltip: { ...tooltip(p), trigger: "axis" },
      xAxis: {
        type: "value",
        name: multiple ? "multiple of today's load" : sweep.driver,
        nameLocation: "middle",
        nameGap: 26,
        min: xs[0] ?? 0,
        max: xs.at(-1) ?? 1,
        ...axis(p),
        axisLabel: { color: p.ink3, formatter: xLabel, hideOverlap: true },
      },
      yAxis: [
        {
          type: "value",
          max: yMax,
          axisLabel: { color: p.ink3, formatter: "{value}%" },
          splitLine: axis(p).splitLine,
        },
        {
          type: "value",
          show: priced,
          axisLabel: { color: p.ink3, formatter: (v: number) => moneyCompact(v) },
          splitLine: { show: false },
        },
      ],
      series: [
        ...lines,
        ...(yMax >= 100
          ? [
              {
                type: "line" as const,
                name: "100% capacity",
                data: [],
                itemStyle: { color: p.bands.high },
                lineStyle: { color: p.bands.high, type: "dashed" as const },
                markLine: {
                  symbol: "none",
                  silent: true,
                  lineStyle: { color: p.bands.high, type: "dashed" as const },
                  label: { show: false },
                  data: [{ yAxis: 100 }],
                },
              },
            ]
          : []),
        ...(priced ? [cost] : []),
      ],
    },
    table,
  };
}

/**
 * Resources against load levels; every cell is labelled with its percentage and carries its
 * band's colour and pattern. The busiest rows are drawn (the table lists all).
 */
export function toHeatmap(sweep: Sweep, p: ChartPalette, view: Labels): ChartSpec {
  const multiple = sweep.driver === "driver scale" && sweep.base_value === 1;
  const levels = sweep.scales.map((s) => (multiple ? `${count(s)}×` : count(s * sweep.base_value)));
  const driver = multiple ? "multiple of today's load" : sweep.driver;
  const all = busiest(sweep);
  const table: DataTable = {
    caption: "Utilisation at each load level",
    headers: ["Resource", ...levels],
    rows: all.map((s) => [seriesName(view, s), ...s.utilisation.map((u) => percent(u))]),
  };
  if (levels.length === 0) return { option: {}, empty: NO_SWEEP_POINTS, table };
  if (all.length === 0) {
    return {
      option: {},
      empty:
        "No resource under load has a capacity figure, so there is nothing to shade. Add a benchmark to assess them.",
      table,
    };
  }
  const rows = all.slice(0, HEATMAP_MAX_ROWS).reverse(); // the busiest row on top
  const names = rows.map((s) => seriesName(view, s));
  const longest = Math.max(...names.map((n) => textWidth(truncate(n, 30), 11)));
  const data = rows.flatMap((s, y) =>
    sweep.scales.map((_, x) => {
      const u = s.utilisation[x] ?? 0;
      const decal = bandDecal(p, bandOfUtilisation(u));
      return {
        value: [x, y, Math.round(u * 100)],
        ...(decal ? { itemStyle: { decal } } : {}),
      };
    }),
  );
  const note = shownNote(rows.length, all.length, "rows");
  return {
    minHeight: rows.length * 22 + 96,
    ...(note ? { note } : {}),
    option: {
      ...base(p),
      aria: { enabled: true, decal: { show: false } },
      grid: { left: Math.min(220, longest + 16), right: 16, top: 8, bottom: 72 },
      tooltip: {
        ...tooltip(p),
        formatter: (tip: TipParams) => {
          const x = firstOf(tip);
          const v = x && Array.isArray(x.value) ? x.value : [];
          const row = names[Number(v[1])] ?? "";
          const level = levels[Number(v[0])] ?? "";
          return `${row} at ${level} ${multiple ? "today's load" : sweep.driver}: ${String(v[2] ?? "")}% of capacity`;
        },
      },
      xAxis: {
        type: "category",
        data: levels,
        name: driver,
        nameLocation: "middle",
        nameGap: 28,
        ...axis(p),
        axisLabel: { color: p.ink3, hideOverlap: true },
        splitLine: { show: false },
      },
      yAxis: {
        type: "category",
        data: names,
        ...axis(p),
        splitLine: { show: false },
        axisLabel: {
          color: p.ink2,
          fontSize: 11,
          width: Math.min(204, longest),
          overflow: "truncate",
          ellipsis: "…",
        },
      },
      visualMap: {
        type: "piecewise",
        orient: "horizontal",
        left: "center",
        bottom: 0,
        dimension: 2,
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
          labelLayout: { hideOverlap: true },
          label: {
            show: true,
            color: p.ink,
            backgroundColor: p.surface,
            borderRadius: 2,
            padding: [1, 3],
            fontSize: 10,
            formatter: (x: Params) => (Array.isArray(x.value) ? String(x.value[2] ?? "") : ""),
          },
          itemStyle: { borderColor: p.surface, borderWidth: 1 },
        },
      ],
    },
    table,
  };
}

/** The most resources the waterfall names; smaller changes are summed in one step. */
export const WATERFALL_MAX_STEPS = 10;

/**
 * Baseline total, each resource's change, scenario total. The largest changes get a step of
 * their own; the rest are summed in one "Other changes" step.
 */
export function toWaterfall(c: Comparison, p: ChartPalette, view: Labels): ChartSpec {
  const sorted = [...c.resources]
    .filter((d) => Math.abs(d.cost_delta) >= 0.5)
    .sort((a, b) => Math.abs(b.cost_delta) - Math.abs(a.cost_delta));
  const named = sorted.slice(0, WATERFALL_MAX_STEPS);
  const restDelta = sorted.slice(WATERFALL_MAX_STEPS).reduce((s, d) => s + d.cost_delta, 0);
  const steps = [
    ...named.map((d) => ({ label: labelOf(view, d.address), delta: d.cost_delta })),
    ...(sorted.length > WATERFALL_MAX_STEPS
      ? [
          {
            label: `Other changes (${String(sorted.length - WATERFALL_MAX_STEPS)})`,
            delta: restDelta,
          },
        ]
      : []),
  ];
  const categories = [c.base.name, ...steps.map((d) => d.label), c.other.name];
  const helper: number[] = [0];
  const visible: { value: number; itemStyle: { color: string } }[] = [
    { value: c.base.total_monthly, itemStyle: { color: p.ink3 } },
  ];
  let running = c.base.total_monthly;
  for (const d of steps) {
    const next = running + d.delta;
    helper.push(Math.min(running, next));
    visible.push({
      value: Math.abs(d.delta),
      itemStyle: { color: d.delta > 0 ? p.bands.high : p.bands.low },
    });
    running = next;
  }
  helper.push(0);
  visible.push({ value: c.other.total_monthly, itemStyle: { color: p.series[0] ?? p.ink } });
  const unpriced = Math.max(c.base.unpriced, c.other.unpriced);
  const notes = [
    steps.length === 0 ? "No resource's monthly cost changes by 50 cents or more." : null,
    unpriced > 0
      ? `Totals leave out items without a price (${String(c.base.unpriced)} in ${c.base.name}, ${String(c.other.unpriced)} in ${c.other.name}).`
      : null,
  ].filter((x): x is string => x !== null);
  return {
    ...(notes.length ? { note: notes.join(" ") } : {}),
    option: {
      ...base(p),
      grid: { left: 56, right: 16, top: 28, bottom: 64 },
      tooltip: { ...tooltip(p), trigger: "axis", axisPointer: { type: "shadow" } },
      xAxis: {
        type: "category",
        data: categories,
        ...axis(p),
        splitLine: { show: false },
        axisLabel: {
          color: p.ink3,
          interval: 0,
          rotate: categories.length > 5 ? 30 : 0,
          width: categories.length > 5 ? 96 : 120,
          overflow: "truncate",
          ellipsis: "…",
        },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: p.ink3, formatter: (v: number) => moneyCompact(v) },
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
          labelLayout: { hideOverlap: true },
          label: {
            show: true,
            position: "top",
            color: p.ink,
            fontSize: 11,
            formatter: (x: Params) =>
              x.dataIndex === 0
                ? costTotal(c.base.total_monthly, c.base.unpriced).text
                : x.dataIndex === visible.length - 1
                  ? costTotal(c.other.total_monthly, c.other.unpriced).text
                  : signedMoney(steps[x.dataIndex - 1]?.delta ?? 0),
          },
        },
      ],
    },
    table: {
      caption: `Monthly cost from ${c.base.name} to ${c.other.name}`,
      headers: ["Step", "Monthly"],
      rows: [
        [c.base.name, costTotal(c.base.total_monthly, c.base.unpriced).text],
        ...sorted.map((d) => [labelOf(view, d.address), signedMoney(d.cost_delta)]),
        [c.other.name, costTotal(c.other.total_monthly, c.other.unpriced).text],
      ],
    },
  };
}

/** Requests per second across a day, from the scenario's time profile. */
export function toTimeOfDay(evaluation: Evaluation, p: ChartPalette): ChartSpec {
  const profile = evaluation.load.time_profile ?? [];
  if (profile.length === 0) {
    return {
      option: {},
      empty: "This scenario has no time-of-day profile, so load is the same every hour.",
      table: {
        caption: "Actions per second by hour of day",
        headers: ["Hour", "Actions/s"],
        rows: [],
      },
    };
  }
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
