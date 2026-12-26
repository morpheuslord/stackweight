/**
 * The load flow: where traffic enters, which services the load definition sends it through,
 * and where it ends, laid out left to right. Pure functions; the diagram draws the result.
 *
 * Entries are the drivers (one node each): every action is drawn from the driver its rate
 * reads (a rate driver before a count driver, so "page_views per user" beats "users"). The
 * engine's hops say how much of each action moves from one end to the next; hops of counted
 * operations (requests, writes, reads) are the traffic. Byte hops are drawn as thin data lines
 * only where no counted operation joins the same two ends. Hops that start at "internet" start
 * at the drivers; hops that end at "internet" or a third-party service end at an outside node.
 *
 * Columns follow the longest path from the entries; ends with nothing going on (storage,
 * databases, outside) are pushed to the last column so the outputs line up on the right.
 */
import type { GraphView, LoadHop, LoadResult } from "../api/types";
import { count, percent } from "../format";
import { bandOf } from "../lenses/bands";
import type { Band } from "../lenses/types";
import type { Point } from "./types";

export const INTERNET = "internet";
export const DRIVER_PREFIX = "driver:";
export const OUTSIDE_PREFIX = "out:";
/** The unit of counted operations, the traffic the load flow draws. */
export const COUNTED_UNIT = "ops/s";

export const LF_SIZE = {
  driver: { width: 176, height: 84 },
  resource: { width: 176, height: 86 },
  outside: { width: 150, height: 52 },
} as const;
/** The rack of a part that scales, with the requests that come into it. */
export const LF_RACK_ROW = 32;
/** Room between columns, where the links and their rate labels run. */
export const COLUMN_GAP = 116;
/** Every column is as wide as the widest node. */
export const LF_COLUMN_WIDTH = Math.max(...Object.values(LF_SIZE).map((s) => s.width));
const ROW_GAP = 26;
/** Link widths: a floor that stays visible, up to a band as wide as a thick marker. */
export const LINK_MIN = 1.5;
export const LINK_MAX = 16;
const DATA_WIDTH = 1.25;
/** Most links that print their rate at once; the busiest keep theirs. */
export const MAX_LINK_LABELS = 10;
/** Bottleneck ranks marked on the canvas. */
const RANKS = 3;

export type LoadFlowNodeKind = "driver" | "resource" | "outside";

export interface LoadFlowDriver {
  name: string;
  kind: "count" | "rate";
  /** The driver's own value (a count, or a rate per entity). */
  value: number;
  /** Events per second its actions add up to, at average load. */
  per_second: number;
  /** For a rate per entity: the count it is per, and that count. */
  per: string | null;
  per_count: number | null;
  actions: { name: string; per_second: number }[];
}

export interface LoadFlowNode {
  id: string;
  kind: LoadFlowNodeKind;
  label: string;
  /** Resource type, for its service tag. */
  type: string | null;
  column: number;
  x: number;
  y: number;
  width: number;
  height: number;
  /** Counted operations per second arriving, at average load. */
  inbound: number;
  /** `inbound` as a share of every counted operation the stack's resources handle. */
  share: number;
  utilisation: number | null;
  band: Band | null;
  /** Bottleneck rank, 1 to 3: 1 is full first when the load grows, with what its scaling adds. */
  rank: number | null;
  /** Drivers whose traffic reaches this node. */
  drivers: string[];
  /** Nothing goes on from here: storage, a database, or outside the stack. */
  output: boolean;
  driver: LoadFlowDriver | null;
}

export interface LoadFlowLink {
  id: string;
  source: string;
  target: string;
  kind: "requests" | "data";
  /** Average amount per second: counted operations, or bytes for a data line. */
  per_second: number;
  by_driver: Record<string, number>;
  operations: string[];
  /** The rules of a balancer that sent the requests this way, each with its share. */
  rules: string[];
  /** The share a balancer's rules give this way, when they divide the requests. */
  divided: number | null;
  /** Vertical offsets of the ends from the node centres, so links stack like a Sankey. */
  sourceOffset: number;
  targetOffset: number;
  width: number;
}

export interface LoadFlowColumn {
  index: number;
  x: number;
  title: string;
}

export interface LoadFlowModel {
  nodes: LoadFlowNode[];
  links: LoadFlowLink[];
  columns: LoadFlowColumn[];
  /** Resources no hop reaches, managed ones first. */
  offPath: string[];
  /** Driver names in the order their entries are drawn. */
  drivers: string[];
  /** Every counted operation per second the stack's resources handle, at average load. */
  totalHandled: number;
  width: number;
  height: number;
}

/**
 * The driver each action is drawn from: a rate driver it reads, else a count driver, else
 * the action itself (a result that names no driver). `peak_factor` never counts.
 */
export function entryDriverOf(load: LoadResult): (action: string) => string {
  const kinds = new Map(load.drivers.map((d) => [d.name, d.kind]));
  const cache = new Map<string, string>();
  return (action) => {
    const hit = cache.get(action);
    if (hit) return hit;
    const names = (load.action_drivers[action] ?? []).filter((n) => n !== "peak_factor").sort();
    const rate = names.find((n) => kinds.get(n) === "rate");
    const pick = rate ?? names[0] ?? action;
    cache.set(action, pick);
    return pick;
  };
}

/**
 * Log scale over the range drawn, with a floor: the quietest link is a hairline, the busiest
 * is LINK_MAX wide, and ten times the traffic reads as a clearly wider band.
 */
export function linkWidth(value: number, max: number, min = max): number {
  if (value <= 0 || max <= 0) return LINK_MIN;
  const floor = Math.max(Number.EPSILON, Math.min(min, max));
  const t = max === floor ? 1 : Math.log(value / floor + 1) / Math.log(max / floor + 1);
  return LINK_MIN + (LINK_MAX - LINK_MIN) * Math.min(1, Math.max(0, t));
}

/** "1,500/s", or bytes per second for a data line ("12 MB/s"). */
export function linkLabel(link: Pick<LoadFlowLink, "kind" | "per_second">, value?: number): string {
  const v = value ?? link.per_second;
  return link.kind === "data" ? bytesPerSecond(v) : `${count(v)}/s`;
}

export interface RuleShare {
  /** "aws_lb_listener.https, default action: 90%". */
  rules: string[];
  shares: number[];
}

/** What the balancers' rules say about each way between two ends, keyed "source target". */
export function ruleShares(load: LoadResult): Map<string, RuleShare> {
  const out = new Map<string, RuleShare>();
  const add = (from: string, to: string, rule: string, share: number) => {
    const key = `${from}\u0000${to}`;
    const known = out.get(key) ?? { rules: [], shares: [] };
    const said = `${rule}: ${percent(share)}`;
    if (!known.rules.includes(said)) known.rules.push(said);
    known.shares.push(share);
    out.set(key, known);
  };
  for (const r of load.requests)
    for (const way of r.routes ?? []) {
      const rule = way.rules.at(-1);
      if (!rule || way.standby) continue;
      for (const from of way.path.at(-1) ?? [])
        for (const to of way.at)
          add(from, to, `${rule.source}, ${rule.label}`, way.share / way.at.length);
    }
  for (const hop of load.hop_shares ?? [])
    for (const h of load.hops) {
      const share = hop.shares[h.target];
      if (share !== undefined) add(h.source, h.target, hop.source, share);
    }
  return out;
}

/** The share to print on a link: only where rules divide, and all agree on it. */
function dividedBy(found: RuleShare | undefined): number | null {
  const first = found?.shares[0];
  if (first === undefined || first >= 0.9995) return null;
  return found?.shares.every((s) => Math.abs(s - first) < 1e-6) ? first : null;
}

function bytesPerSecond(v: number): string {
  const units = ["B/s", "KB/s", "MB/s", "GB/s", "TB/s"];
  let n = v;
  let i = 0;
  while (n >= 1000 && i < units.length - 1) {
    n /= 1000;
    i += 1;
  }
  return `${count(n)} ${units[i] ?? "B/s"}`;
}

/** "12% of traffic · 53/s": a resource's share of the requests the stack handles. */
export function shareLabel(inbound: number, share: number): string {
  const pct = share > 0 && share < 0.01 ? "<1%" : percent(share);
  return `${pct} of traffic · ${count(inbound)}/s`;
}

/**
 * Counted operations per second each resource handles, at average load: what arrives along
 * the hops. Without hops (older results), the largest per-second demand the result records.
 */
export function trafficByResource(load: LoadResult): Map<string, number> {
  const out = new Map<string, number>();
  const counted = load.hops.filter((h) => h.unit === COUNTED_UNIT);
  if (counted.length) {
    for (const h of counted) {
      if (h.target === INTERNET) continue;
      out.set(h.target, (out.get(h.target) ?? 0) + h.per_second);
    }
    return out;
  }
  for (const r of Object.values(load.resources)) {
    const rates = r.dimensions
      .filter((d) => /(_per_s|[a-z]\/s)$/.test(d.dimension) && !d.dimension.endsWith("ms/s"))
      .map((d) => d.demand_expected);
    if (rates.length) out.set(r.address, Math.max(...rates));
  }
  return out;
}

/**
 * Each resource's share of the requests the stack's resources handle, and its rate at average
 * load: what the map prints on a part nobody has a capacity figure for.
 */
export function trafficShares(
  view: GraphView,
  load: LoadResult,
): Map<string, { rate: number; share: number; percent: string }> {
  const traffic = trafficByResource(load);
  const total = view.resources.reduce((s, r) => s + (traffic.get(r.address) ?? 0), 0);
  const out = new Map<string, { rate: number; share: number; percent: string }>();
  for (const r of view.resources) {
    const rate = traffic.get(r.address) ?? 0;
    if (rate <= 0) continue;
    const share = rate / total;
    out.set(r.address, { rate, share, percent: share < 0.01 ? "<1%" : percent(share) });
  }
  return out;
}

interface Acc {
  source: string;
  target: string;
  kind: "requests" | "data";
  per_second: number;
  by_driver: Record<string, number>;
  operations: Set<string>;
}

/** Hops to drawable ends: entries become drivers, outside ends become outside nodes. */
function aggregate(
  hops: LoadHop[],
  isOutside: (end: string) => boolean,
  driverOf: (action: string) => string,
): Acc[] {
  const counted = hops.filter((h) => h.unit === COUNTED_UNIT);
  const pairs = new Set(counted.map((h) => `${h.source}\u0000${h.target}`));
  const data = hops.filter(
    (h) => h.unit === "B/s" && !pairs.has(`${h.source}\u0000${h.target}`) && h.per_second > 0,
  );
  const acc = new Map<string, Acc>();
  const add = (h: LoadHop, kind: Acc["kind"]) => {
    const target = isOutside(h.target) ? `${OUTSIDE_PREFIX}${h.target}` : h.target;
    const entries: [string, Record<string, number>][] = [];
    if (isOutside(h.source)) {
      const byDriver = new Map<string, Record<string, number>>();
      for (const [action, v] of Object.entries(h.by_action)) {
        const d = driverOf(action);
        const slot = byDriver.get(d) ?? {};
        slot[action] = v;
        byDriver.set(d, slot);
      }
      for (const [d, actions] of byDriver) entries.push([`${DRIVER_PREFIX}${d}`, actions]);
    } else {
      entries.push([h.source, h.by_action]);
    }
    for (const [source, actions] of entries) {
      if (source === target) continue;
      const key = `${source}\u0000${target}\u0000${kind}`;
      const a = acc.get(key) ?? {
        source,
        target,
        kind,
        per_second: 0,
        by_driver: {},
        operations: new Set<string>(),
      };
      for (const [action, v] of Object.entries(actions)) {
        if (v <= 0) continue;
        const d = driverOf(action);
        a.per_second += v;
        a.by_driver[d] = (a.by_driver[d] ?? 0) + v;
      }
      a.operations.add(h.operation);
      if (a.per_second > 0) acc.set(key, a);
    }
  };
  counted.forEach((h) => {
    add(h, "requests");
  });
  data.forEach((h) => {
    add(h, "data");
  });
  return [...acc.values()];
}

/** Longest path from the entries, ignoring links that close a cycle. */
function columnsOf(ids: string[], links: Acc[], entries: Set<string>): Map<string, number> {
  const out = new Map<string, string[]>();
  for (const l of links) out.set(l.source, [...(out.get(l.source) ?? []), l.target]);
  // Depth-first from the entries (then any node left over) marks the links that close a cycle.
  const state = new Map<string, 1 | 2>();
  const back = new Set<string>();
  const visit = (id: string) => {
    state.set(id, 1);
    for (const next of out.get(id) ?? []) {
      const s = state.get(next);
      if (s === 1) back.add(`${id}\u0000${next}`);
      else if (s === undefined) visit(next);
    }
    state.set(id, 2);
  };
  [...entries, ...ids].forEach((id) => {
    if (!state.has(id)) visit(id);
  });
  const forward = links.filter((l) => !back.has(`${l.source}\u0000${l.target}`));
  const col = new Map(ids.map((id) => [id, entries.has(id) ? 0 : 1]));
  // Relax along the forward (acyclic) links; at most one pass per node.
  for (let pass = 0; pass < ids.length; pass += 1) {
    let changed = false;
    for (const l of forward) {
      const next = (col.get(l.source) ?? 0) + 1;
      if (next > (col.get(l.target) ?? 0)) {
        col.set(l.target, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  return col;
}

/** Orders each column by where its links come from and go to (a few barycentre sweeps). */
function orderColumns(
  byColumn: Map<number, string[]>,
  links: Acc[],
  weight: (id: string) => number,
  last: (id: string) => boolean,
): void {
  const pos = new Map<string, number>();
  const place = (ids: string[]) => {
    ids.forEach((id, i) => pos.set(id, i));
  };
  const cols = [...byColumn.keys()].sort((a, b) => a - b);
  for (const c of cols) {
    const ids = byColumn.get(c) ?? [];
    ids.sort((a, b) => weight(b) - weight(a) || a.localeCompare(b));
    place(ids);
  }
  const sweep = (c: number, side: "source" | "target") => {
    const ids = byColumn.get(c);
    if (!ids) return;
    const other = side === "source" ? "target" : "source";
    const centre = (id: string): number => {
      const ends = links.filter((l) => l[other] === id && pos.has(l[side]));
      const total = ends.reduce((s, l) => s + l.per_second, 0);
      if (!ends.length || total <= 0) return pos.get(id) ?? 0;
      return ends.reduce((s, l) => s + (pos.get(l[side]) ?? 0) * l.per_second, 0) / total;
    };
    const keys = new Map(ids.map((id) => [id, centre(id)]));
    ids.sort(
      (a, b) =>
        Number(last(a)) - Number(last(b)) ||
        (keys.get(a) ?? 0) - (keys.get(b) ?? 0) ||
        a.localeCompare(b),
    );
    place(ids);
  };
  for (let round = 0; round < 4; round += 1) {
    for (const c of cols.slice(1)) sweep(c, "source");
    for (const c of [...cols].reverse().slice(1)) sweep(c, "target");
  }
  for (const c of cols.slice(1)) sweep(c, "source");
}

/** Stacks each node's links on its side, busiest band centred like a Sankey's. */
function stackPorts(nodes: Map<string, LoadFlowNode>, links: LoadFlowLink[]): void {
  const centreY = (id: string) => {
    const n = nodes.get(id);
    return n ? n.y + n.height / 2 : 0;
  };
  const stack = (group: LoadFlowLink[], side: "source" | "target", height: number) => {
    const other = side === "source" ? "target" : "source";
    group.sort((a, b) => centreY(a[other]) - centreY(b[other]) || a.id.localeCompare(b.id));
    const gap = 2;
    const total = group.reduce((s, l) => s + l.width, 0) + gap * (group.length - 1);
    const room = Math.max(8, height - 16);
    const scale = total > room ? room / total : 1;
    let at = -(total * scale) / 2;
    for (const l of group) {
      const w = l.width * scale;
      const mid = at + w / 2;
      if (side === "source") l.sourceOffset = mid;
      else l.targetOffset = mid;
      at += w + gap * scale;
    }
  };
  for (const n of nodes.values()) {
    stack(
      links.filter((l) => l.source === n.id),
      "source",
      n.height,
    );
    stack(
      links.filter((l) => l.target === n.id),
      "target",
      n.height,
    );
  }
}

const COLUMN_TITLE = { entry: "Where traffic enters", middle: "Processing", end: "Where it ends" };

/** The load flow of an evaluation: nodes, links and where each sits. */
export function buildLoadFlow(
  view: GraphView,
  load: LoadResult,
  scaling?: ReadonlySet<string>,
): LoadFlowModel {
  const resources = new Map(view.resources.map((r) => [r.address, r]));
  const externals = new Map(view.externals.map((e) => [e.id, e]));
  const isOutside = (end: string) => end === INTERNET || externals.has(end);
  const driverOf = entryDriverOf(load);
  const acc = aggregate(load.hops, isOutside, driverOf);

  const ids = [...new Set(acc.flatMap((l) => [l.source, l.target]))];
  const entries = new Set(ids.filter((id) => id.startsWith(DRIVER_PREFIX)));
  const col = columnsOf(ids, acc, entries);
  const hasOut = new Set(acc.map((l) => l.source));
  const lastCol = Math.max(0, ...col.values());
  for (const id of ids) {
    if (!entries.has(id) && !hasOut.has(id)) col.set(id, Math.max(lastCol, 1));
  }

  const inbound = new Map<string, number>();
  const reached = new Map<string, Set<string>>();
  for (const l of acc) {
    if (l.kind === "requests") inbound.set(l.target, (inbound.get(l.target) ?? 0) + l.per_second);
    const set = reached.get(l.target) ?? new Set<string>();
    Object.keys(l.by_driver).forEach((d) => set.add(d));
    reached.set(l.target, set);
  }
  const totalHandled = [...inbound.entries()]
    .filter(([id]) => !id.startsWith(OUTSIDE_PREFIX))
    .reduce((s, [, v]) => s + v, 0);

  const ranks = new Map<string, number>();
  for (const b of [...load.bottlenecks].sort((a, b) => a.rank - b.rank)) {
    if (ranks.size >= RANKS) break;
    if (!ranks.has(b.address)) ranks.set(b.address, ranks.size + 1);
  }

  const driverValues = new Map(load.drivers.map((d) => [d.name, d]));
  const driverActions = new Map<string, { name: string; per_second: number }[]>();
  for (const [action, rate] of Object.entries(load.actions)) {
    const d = driverOf(action);
    driverActions.set(d, [...(driverActions.get(d) ?? []), { name: action, per_second: rate }]);
  }

  const nodes = new Map<string, LoadFlowNode>();
  for (const id of ids) {
    const kind: LoadFlowNodeKind = id.startsWith(DRIVER_PREFIX)
      ? "driver"
      : id.startsWith(OUTSIDE_PREFIX)
        ? "outside"
        : "resource";
    const size = LF_SIZE[kind];
    let driver: LoadFlowDriver | null = null;
    let label = id;
    let type: string | null = null;
    if (kind === "driver") {
      const name = id.slice(DRIVER_PREFIX.length);
      const v = driverValues.get(name);
      const actions = (driverActions.get(name) ?? []).sort((a, b) => b.per_second - a.per_second);
      const per = v?.per ?? null;
      driver = {
        name,
        kind: v?.kind ?? "rate",
        value: v?.value ?? 0,
        per_second: actions.reduce((s, a) => s + a.per_second, 0),
        per,
        per_count: per ? (driverValues.get(per)?.value ?? null) : null,
        actions,
      };
      label = name;
    } else if (kind === "outside") {
      const end = id.slice(OUTSIDE_PREFIX.length);
      label = end === INTERNET ? "Internet" : (externals.get(end)?.label ?? end);
    } else {
      const r = resources.get(id);
      label = r?.label ?? id;
      type = r?.type ?? null;
    }
    const u = kind === "resource" ? (load.resources[id]?.peak_utilisation ?? null) : null;
    const into = inbound.get(id) ?? 0;
    nodes.set(id, {
      id,
      kind,
      label,
      type,
      column: col.get(id) ?? 0,
      x: 0,
      y: 0,
      width: size.width,
      height: size.height + (scaling?.has(id) ? LF_RACK_ROW : 0),
      inbound: into,
      share: kind === "resource" && totalHandled > 0 ? into / totalHandled : 0,
      utilisation: u,
      band: u === null ? null : bandOf(u),
      rank: ranks.get(id) ?? null,
      drivers: kind === "driver" ? [label] : [...(reached.get(id) ?? [])].sort(),
      output: kind !== "driver" && !hasOut.has(id),
      driver,
    });
  }

  // Columns, ordered; outside nodes sit at the foot of the last column.
  const byColumn = new Map<number, string[]>();
  for (const n of nodes.values()) byColumn.set(n.column, [...(byColumn.get(n.column) ?? []), n.id]);
  const weight = (id: string) => {
    const n = nodes.get(id);
    return n?.driver?.per_second ?? n?.inbound ?? 0;
  };
  orderColumns(byColumn, acc, weight, (id) => id.startsWith(OUTSIDE_PREFIX));

  const colIndexes = [...byColumn.keys()].sort((a, b) => a - b);
  const colWidth = LF_COLUMN_WIDTH;
  const heights = new Map(
    colIndexes.map((c) => {
      const list = byColumn.get(c) ?? [];
      const h = list.reduce((s, id) => s + (nodes.get(id)?.height ?? 0), 0);
      return [c, h + ROW_GAP * Math.max(0, list.length - 1)];
    }),
  );
  const tallest = Math.max(0, ...heights.values());
  const columns: LoadFlowColumn[] = [];
  colIndexes.forEach((c, i) => {
    const x = i * (colWidth + COLUMN_GAP);
    const title =
      i === 0
        ? COLUMN_TITLE.entry
        : i === colIndexes.length - 1 && colIndexes.length > 1
          ? COLUMN_TITLE.end
          : COLUMN_TITLE.middle;
    columns.push({ index: c, x, title });
    let y = (tallest - (heights.get(c) ?? 0)) / 2;
    for (const id of byColumn.get(c) ?? []) {
      const n = nodes.get(id);
      if (!n) continue;
      n.x = x + (colWidth - n.width) / 2;
      n.y = y;
      y += n.height + ROW_GAP;
    }
  });

  const requestRates = acc.filter((l) => l.kind === "requests").map((l) => l.per_second);
  const maxRequests = Math.max(0, ...requestRates);
  const minRequests = Math.min(maxRequests, ...requestRates);
  const ruled = ruleShares(load);
  const ruleOf = (l: Acc) =>
    l.kind === "requests" ? ruled.get(`${l.source}\u0000${l.target}`) : undefined;
  const links: LoadFlowLink[] = acc
    .map((l) => ({
      id: `${l.source}->${l.target}${l.kind === "data" ? ":data" : ""}`,
      source: l.source,
      target: l.target,
      kind: l.kind,
      per_second: l.per_second,
      by_driver: l.by_driver,
      operations: [...l.operations].sort(),
      rules: ruleOf(l)?.rules ?? [],
      divided: dividedBy(ruleOf(l)),
      sourceOffset: 0,
      targetOffset: 0,
      width: l.kind === "data" ? DATA_WIDTH : linkWidth(l.per_second, maxRequests, minRequests),
    }))
    .sort((a, b) => a.id.localeCompare(b.id));
  stackPorts(nodes, links);

  const onPath = new Set(ids);
  const offPath = view.resources
    .filter((r) => !onPath.has(r.address))
    .sort((a, b) => Number(a.free) - Number(b.free) || a.label.localeCompare(b.label))
    .map((r) => r.address);

  const ordered = colIndexes.flatMap((c) =>
    (byColumn.get(c) ?? []).map((id) => nodes.get(id)).filter((n): n is LoadFlowNode => !!n),
  );
  return {
    nodes: ordered,
    links,
    columns,
    offPath,
    drivers: ordered.filter((n) => n.kind === "driver").map((n) => n.label),
    totalHandled,
    width: columns.length ? (columns.at(-1)?.x ?? 0) + colWidth : 0,
    height: tallest,
  };
}

/**
 * The same drawing at a moment of a played load: every part keeps its place, and only what goes
 * through it changes. Links are as wide as their share of the busiest moment.
 */
export function flowAt(rest: LoadFlowModel, now: LoadFlowModel, busiest: number): LoadFlowModel {
  const nodesNow = new Map(now.nodes.map((n) => [n.id, n]));
  const linksNow = new Map(now.links.map((l) => [l.id, l]));
  const rates = rest.links.filter((l) => l.kind === "requests").map((l) => l.per_second);
  const max = Math.max(0, ...rates) * Math.max(1, busiest);
  const min = Math.min(max, ...rates);
  const nodes = rest.nodes.map((n): LoadFlowNode => {
    const m = nodesNow.get(n.id);
    if (!m) return { ...n, inbound: 0, share: 0, utilisation: n.utilisation === null ? null : 0 };
    const { inbound, share, utilisation, band, driver } = m;
    return { ...n, inbound, share, utilisation, band, driver };
  });
  const links = rest.links.map((l): LoadFlowLink => {
    const m = linksNow.get(l.id);
    const per_second = m?.per_second ?? 0;
    return {
      ...l,
      per_second,
      by_driver: m?.by_driver ?? {},
      width: l.kind === "data" ? l.width : linkWidth(per_second, max, min),
    };
  });
  stackPorts(new Map(nodes.map((n) => [n.id, n])), links);
  return { ...rest, nodes, links, totalHandled: now.totalHandled };
}

/** The ends of a link, on the right side of its source and the left side of its target. */
export function linkEnds(
  link: LoadFlowLink,
  nodes: ReadonlyMap<string, LoadFlowNode>,
): { from: Point; to: Point } | null {
  const s = nodes.get(link.source);
  const t = nodes.get(link.target);
  if (!s || !t) return null;
  return {
    from: { x: s.x + s.width, y: s.y + s.height / 2 + link.sourceOffset },
    to: { x: t.x, y: t.y + t.height / 2 + link.targetOffset },
  };
}

function controls(from: Point, to: Point): [Point, Point] {
  const dx = Math.max(40, (to.x - from.x) / 2);
  return [
    { x: from.x + dx, y: from.y },
    { x: to.x - dx, y: to.y },
  ];
}

/** A horizontal S-curve between the ends; its midpoint is the middle of the two ends. */
export function linkPath(from: Point, to: Point): string {
  const [a, b] = controls(from, to);
  return `M${String(from.x)},${String(from.y)} C${String(a.x)},${String(a.y)} ${String(b.x)},${String(b.y)} ${String(to.x)},${String(to.y)}`;
}

function curveAt(from: Point, to: Point, t: number): Point {
  const [a, b] = controls(from, to);
  const u = 1 - t;
  const w = [u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t] as const;
  return {
    x: w[0] * from.x + w[1] * a.x + w[2] * b.x + w[3] * to.x,
    y: w[0] * from.y + w[1] * a.y + w[2] * b.y + w[3] * to.y,
  };
}

/**
 * Where a link's rate label sits: mid-curve for a link to the next column, and in the first
 * gap for a longer one, so the label never lands on a node the link passes.
 */
export function labelPoint(from: Point, to: Point, gap = COLUMN_GAP): Point {
  if (to.x - from.x <= gap * 1.5) return curveAt(from, to, 0.5);
  const goal = from.x + gap / 2;
  let lo = 0;
  let hi = 0.5;
  for (let i = 0; i < 24; i += 1) {
    const mid = (lo + hi) / 2;
    if (curveAt(from, to, mid).x < goal) lo = mid;
    else hi = mid;
  }
  return curveAt(from, to, (lo + hi) / 2);
}

/** What one driver's traffic touches: its links and every node on them. */
export function traceOf(
  model: Pick<LoadFlowModel, "links">,
  driver: string | null,
): { nodes: Set<string>; links: Set<string> } | null {
  if (!driver) return null;
  const links = model.links.filter((l) => (l.by_driver[driver] ?? 0) > 0);
  const nodes = new Set<string>([`${DRIVER_PREFIX}${driver}`]);
  for (const l of links) {
    nodes.add(l.source);
    nodes.add(l.target);
  }
  return { nodes, links: new Set(links.map((l) => l.id)) };
}

/**
 * The links that print their rate: the busiest few, or, while a driver is traced, every link
 * that carries its traffic.
 */
export function labelledLinks(
  model: Pick<LoadFlowModel, "links">,
  traced: string | null,
): Set<string> {
  if (traced)
    return new Set(
      model.links
        .filter((l) => l.kind === "requests" && (l.by_driver[traced] ?? 0) > 0)
        .map((l) => l.id),
    );
  return new Set(
    model.links
      .filter((l) => l.kind === "requests")
      .sort((a, b) => b.per_second - a.per_second || a.id.localeCompare(b.id))
      .slice(0, MAX_LINK_LABELS)
      .map((l) => l.id),
  );
}
