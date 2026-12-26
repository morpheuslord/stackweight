/**
 * How a part scales, at rest and at a moment of a played load: the counts a rack draws, the
 * moments worth a stop, and the words for all of it. Pure functions; `components/scaling`
 * draws the result, so every view shows the same signs.
 */
import type {
  Environment,
  LoadResult,
  ScaleEvent,
  Scales,
  ScaleTrack,
  Timeline,
} from "./api/types";
import { count, money, percent } from "./format";
import { moment, spell } from "./overtime";

/** Most slots a rack has; with more instances each slot stands for several. */
export const MOST_SLOTS = 12;

export interface Rack {
  unit: string;
  /** Instances that work; null when the count at rest is not known. */
  ready: number | null;
  starting: number;
  draining: number;
  /** Wanted, and without a machine to run on. */
  waiting: number;
  /** Prepared beside the group. */
  warm: number;
  failed: number;
  low: number;
  /** Null when nothing limits it. */
  high: number | null;
  /** At rest: those that scaling adds until the peak, for which the map's figures are. */
  added?: number;
  /** A change that is on its way, or has only just been decided. */
  change: ScaleEvent | null;
}

export type SlotState = "ready" | "added" | "starting" | "draining" | "waiting" | "failed" | "room";

/** A part of a slot, from left to right, as shares of its width. */
export interface SlotPart {
  state: SlotState;
  from: number;
  to: number;
}

export interface Slots {
  /** Instances one slot stands for. */
  each: number;
  slots: SlotPart[][];
  /** Slots under the bracket: always there. */
  low: number;
  /** There is no maximum, so the rack stays open at its end. */
  open: boolean;
  full: boolean;
}

const ONES: Record<string, string> = {
  instances: "instance",
  pods: "pod",
  nodes: "node",
  tasks: "task",
  Jobs: "Job",
  shards: "shard",
  vCores: "vCore",
  "RU/s": "RU/s",
  replicas: "replica",
  readers: "reader",
  environments: "environment",
  ACUs: "ACU",
  "read units": "read unit",
  "write units": "write unit",
};

const SMALL = 1e-6;

/** "5", "1.5", "107", "1,200" */
export function countText(n: number): string {
  if (n >= 20) return Math.round(n).toLocaleString("en-US");
  return String(Math.round(n * 10) / 10);
}

export function countOf(n: number, unit: string): string {
  return `${countText(n)} ${n === 1 ? (ONES[unit] ?? unit.replace(/s$/, "")) : unit}`;
}

/** Bought or billed as an amount; nothing there takes one request or another. */
export const isAmount = (unit: string): boolean =>
  /units$|^(ACUs|vCores|RU\/s|environments|prepared environments)$/.test(unit);

export const boundsText = (s: { low: number; high: number | null }): string =>
  s.high === null
    ? `${countText(s.low)} or more`
    : s.low === s.high
      ? countText(s.low)
      : `${countText(s.low)} to ${countText(s.high)}`;

/* ---------- The state at a moment ---------- */

/** What a part starts with. A platform that follows the load by itself starts with its fewest. */
export const startOf = (s: Scales, peak: Peak | null | undefined): number | null =>
  s.now ?? (peak?.atStart ? s.low : null);

export const atRest = (s: Scales, peak: Peak | null = null): Rack => ({
  unit: s.unit,
  ready: startOf(s, peak),
  added: peak ? Math.max(0, peak.count - (startOf(s, peak) ?? peak.count)) : 0,
  starting: 0,
  draining: 0,
  waiting: 0,
  warm: s.warm,
  failed: 0,
  low: s.low,
  high: s.high ?? null,
  change: null,
});

/** The last item that starts at or before `t`, by binary search. */
function lastBefore<T>(items: readonly T[], t: number, start: (item: T) => number): number {
  let low = 0;
  let high = items.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    const item = items[mid];
    if (item !== undefined && start(item) <= t + SMALL) low = mid + 1;
    else high = mid;
  }
  return low - 1;
}

/** Whether a change is still under way at `t`, or was decided a moment ago. */
const isOn = (e: ScaleEvent, t: number, lately: number): boolean =>
  e.at_s <= t + SMALL && t < Math.max(e.done_s ?? Infinity, e.at_s + lately);

/** Where the instances of a part are at `t` seconds. */
export function rackAt(track: ScaleTrack, t: number, lately = 1): Rack {
  const phases = track.phases;
  const row =
    phases[
      Math.max(
        0,
        lastBefore(phases, t, (p) => p[0]),
      )
    ];
  const event = track.events[lastBefore(track.events, t, (e) => e.at_s)];
  const [, low, high, ready, starting, draining, waiting, warm, failed] = row ?? [
    0,
    0,
    null,
    0,
    0,
    0,
    0,
    0,
    0,
  ];
  return {
    unit: track.unit,
    ready,
    starting,
    draining,
    waiting,
    warm,
    failed,
    low,
    high,
    change: event && isOn(event, t, lately) ? event : null,
  };
}

/** Every instance the part has or wants, those that are leaving included. */
export const present = (r: Rack): number =>
  (r.ready ?? 0) + r.starting + r.draining + r.waiting + r.failed;

/** Nothing more comes: every instance it may have is wanted already. */
export const isFull = (r: Rack): boolean =>
  r.high !== null &&
  r.ready !== null &&
  r.high > r.low &&
  r.ready + (r.added ?? 0) + r.starting + r.waiting + r.failed >= r.high - SMALL;

/** Growing, shrinking, or neither, by the change that is on its way. */
export function way(r: Rack): "up" | "down" | null {
  if (r.change)
    return r.change.after > r.change.before
      ? "up"
      : r.change.after < r.change.before
        ? "down"
        : null;
  if (r.starting + r.waiting > SMALL) return "up";
  return r.draining > SMALL ? "down" : null;
}

/* ---------- Slots ---------- */

/** 1, 2, 5, 10, 20, 25, 50, 100 ... whichever keeps the rack within its slots. */
export function eachOf(most: number, slots = MOST_SLOTS): number {
  if (most <= slots) return 1;
  for (let size = 1; ; size *= 10)
    for (const n of [2, 5, 10]) if (most / (n * size) <= slots) return n * size;
}

/** How many instances a rack needs room for. */
function topOf(r: Rack): number {
  const there = present(r) + (r.added ?? 0);
  return r.high === null ? Math.max(there, r.low, 1) + 1 : Math.max(r.high, there, 1);
}

/** What a slot stands for in racks that are read against each other. */
export const sharedEach = (racks: readonly (Rack | null)[], most = MOST_SLOTS): number =>
  eachOf(Math.max(1, ...racks.flatMap((r) => (r ? [topOf(r)] : []))), most);

export function slotsOf(r: Rack, each = eachOf(topOf(r))): Slots {
  const open = r.high === null;
  const top = topOf(r);
  const runs: [SlotState, number][] = [
    ["ready", r.ready ?? 0],
    ["failed", r.failed],
    ["starting", r.starting],
    ["waiting", r.waiting],
    ["draining", r.draining],
    ["added", r.added ?? 0],
  ];
  const count = Math.max(1, Math.ceil(top / each - SMALL));
  const slots: SlotPart[][] = Array.from({ length: count }, () => []);
  let at = 0;
  const put = (state: SlotState, until: number) => {
    while (at < until - SMALL) {
      const i = Math.min(count - 1, Math.floor(at / each + SMALL));
      const end = Math.min(until, (i + 1) * each);
      slots[i]?.push({ state, from: at / each - i, to: end / each - i });
      at = end;
    }
  };
  for (const [state, n] of runs) if (n > SMALL) put(state, at + n);
  put("room", count * each);
  return { each, slots, low: Math.min(count, r.low / each), open, full: isFull(r) };
}

/* ---------- Words ---------- */

/** What a screen reader hears: "5 instances, 2 starting, most 12". */
export function rackWords(r: Rack): string {
  const parts = [
    r.ready === null ? `scales, ${boundsText(r)} ${r.unit}` : countOf(r.ready, r.unit),
  ];
  const add = (n: number, words: string) => {
    if (n > SMALL) parts.push(`${countText(n)} ${words}`);
  };
  add(r.added ?? 0, "more by the peak");
  add(r.starting, "starting");
  add(r.waiting, "waiting for a place");
  add(r.draining, "finishing their requests");
  add(r.failed, "not working");
  add(r.warm, "kept ready");
  if (r.ready !== null)
    parts.push(
      isFull(r)
        ? "the most it may have"
        : r.high === null
          ? `fewest ${countText(r.low)}, no limit`
          : `fewest ${countText(r.low)}, most ${countText(r.high)}`,
    );
  return parts.join(", ");
}

/** "+2", "-1": what a change does to the count. */
export function changeText(e: ScaleEvent): string {
  const d = e.after - e.before;
  return `${d > 0 ? "+" : "\u2212"}${countText(Math.abs(d))}`;
}

/** "+$0.19 an hour"; empty where one of them has no price. */
export function costText(e: ScaleEvent): string {
  const usd = e.usd_per_hour === null || e.usd_per_hour === undefined ? 0 : Number(e.usd_per_hour);
  if (!usd) return "";
  const size = Math.abs(usd);
  const shown = size < 0.01 ? "under $0.01" : money(size, { cents: true });
  return `${usd > 0 ? "+" : "\u2212"}${shown} an hour`;
}

/** "web 3 to 5: CPU 84% over 60%, +$0.19 an hour" */
export function eventText(e: ScaleEvent, label: string): string {
  const cost = costText(e);
  return `${label} ${countText(e.before)} to ${countText(e.after)}${e.at_most ? ", the most" : ""}: ${e.text}${cost ? `, ${cost}` : ""}`;
}

/** Longer than this it is no single start, but a count that moves with the load. */
const A_MOVE_S = 1800;

/** "ready after 2 min", or "over 9 h" for a count that follows the load in small steps. */
export function doneText(e: ScaleEvent): string {
  if (e.done_s === null || e.done_s === undefined || e.done_s - e.at_s < 1) return "";
  const after = spell(e.done_s - e.at_s);
  if (e.done_s - e.at_s > A_MOVE_S) return `over ${after}`;
  return e.after > e.before ? `ready after ${after}` : `gone after ${after}`;
}

/* ---------- Finding the part ---------- */

/** What scaling makes of a part by the peak. */
export interface Peak {
  count: number;
  /** How busy the peak would keep those it starts with, where that is known. */
  atStart: number | null;
}

/** One part of the map: how it scales at rest, and what it did when a load was played. */
export interface Part {
  scales: Scales | null;
  track: ScaleTrack | null;
  peak?: Peak | null;
}

/** The dimensions that count a table's units; every other one is about the group itself. */
const UNITS_OF: Record<string, string> = {
  db_read_per_s: "read units",
  db_write_per_s: "write units",
};

/** What scaling adds to one part by the peak: of several limits, the one it helps most. */
function peakOf(load: LoadResult | undefined, address: string, unit: string): Peak | null {
  if (unit === "prepared environments") return null;
  const ofTable = Object.values(UNITS_OF).includes(unit);
  const about = (load?.resources[address]?.dimensions ?? []).filter(
    (d) => d.instances && (!ofTable || UNITS_OF[d.dimension] === unit),
  );
  if (!about.length) return null;
  return {
    count: Math.max(...about.map((d) => d.instances ?? 0)),
    atStart: Math.max(...about.map((d) => d.at_start ?? 0)) || null,
  };
}

const spread = (address: string, members?: string[]): string[] =>
  members?.length ? members : [address];

/** By address on the map: what scales there. A table has one entry for reads, one for writes. */
export function partsOf(
  scales: readonly Scales[] | undefined,
  timeline: Timeline | null | undefined,
  load?: LoadResult,
): Map<string, Part[]> {
  const out = new Map<string, Part[]>();
  const add = (address: string, unit: string, part: Partial<Part>) => {
    const list = out.get(address) ?? [];
    const known = list.find((p) => (p.track ?? p.scales)?.unit === unit);
    if (known) Object.assign(known, part);
    else list.push({ scales: null, track: null, ...part });
    out.set(address, list);
  };
  for (const s of scales ?? [])
    for (const a of spread(s.address, s.members)) add(a, s.unit, { scales: s });
  for (const t of timeline?.scaling ?? [])
    for (const a of spread(t.address, t.members)) add(a, t.unit, { track: t });
  for (const [address, parts] of out)
    for (const p of parts)
      p.peak = peakOf(load, address, p.scales?.unit ?? p.track?.unit ?? "instances");
  return out;
}

/** What a map draws for a part: at rest without a moment, else as it is then. */
export function rackOf(part: Part, at: number | null, lately = 1): Rack | null {
  if (at !== null && part.track) return rackAt(part.track, at, lately);
  if (part.scales) return atRest(part.scales, part.peak);
  return part.track ? { ...rackAt(part.track, 0, 0), change: null } : null;
}

export interface Together {
  /** Everything that comes in whole instances, added up; null when nothing inside does. */
  rack: Rack | null;
  /** How many parts scale. */
  parts: number;
  /** Instances that are being added and taken away; null when nothing is. */
  up: number | null;
  down: number | null;
}

/** What scales inside a folded frame, as one rack. A part with several addresses counts once. */
export function togetherOf(parts: readonly Part[], at: number | null, lately = 1): Together | null {
  const seen = new Set<unknown>();
  const mine = parts.filter((p) => {
    const it = p.scales ?? p.track;
    return it && !seen.has(it) && seen.add(it);
  });
  if (!mine.length) return null;
  const out: Together = { rack: null, parts: mine.length, up: null, down: null };
  for (const p of mine) {
    const r = rackOf(p, at, lately);
    if (!r) continue;
    // Units of a table and the like can't be added to instances, but their direction shows.
    const by = r.change && !isAmount(r.unit) ? Math.abs(r.change.after - r.change.before) : 0;
    if (r.change && way(r) === "up") out.up = (out.up ?? 0) + by;
    if (r.change && way(r) === "down") out.down = (out.down ?? 0) + by;
    if (r.ready === null || isAmount(r.unit)) continue;
    const all = out.rack;
    out.rack = all
      ? {
          unit: all.unit === r.unit ? r.unit : "instances",
          ready: (all.ready ?? 0) + r.ready,
          added: (all.added ?? 0) + (r.added ?? 0),
          starting: all.starting + r.starting,
          draining: all.draining + r.draining,
          waiting: all.waiting + r.waiting,
          warm: all.warm + r.warm,
          failed: all.failed + r.failed,
          low: all.low + r.low,
          high: all.high === null || r.high === null ? null : all.high + r.high,
          change: null,
        }
      : { ...r, change: null };
  }
  return out;
}

/** "4 parts scale: 22 instances, 2 starting, fewest 9, most 60" */
export function togetherWords(t: Together): string {
  const head = t.parts === 1 ? "1 part scales" : `${String(t.parts)} parts scale`;
  return t.rack ? `${head}: ${rackWords(t.rack)}` : head;
}

/** "with the 8 instances it scales to, 210% with the 2 it starts with"; empty where none come. */
export function peakWords(parts: readonly Part[] | undefined): string {
  const { scales, peak } = parts?.find((p) => p.peak && p.scales) ?? {};
  if (!scales || !peak) return "";
  const now = countText(startOf(scales, peak) ?? scales.low);
  const start = peak.atStart ? `, ${percent(peak.atStart)} with the ${now} it starts with` : "";
  return `with the ${countOf(peak.count, scales.unit)} it scales to${start}`;
}

/** A short name for a part that has no label here: "search" of "…deployment.shop/search". */
export const nameOf = (address: string): string =>
  address
    .replace(/\[[^[\]]*\]$/, "")
    .split(/[./]/)
    .pop() ?? address;

/* ---------- Two versions, and other values ---------- */

export interface Compared {
  before: Rack | null;
  after: Rack | null;
  /** What a slot stands for in both, so that they can be read against each other. */
  each: number;
}

export function comparedOf(before: Scales | null, after: Scales | null): Compared {
  const racks = [before, after].map((s) => (s ? atRest(s) : null));
  return { before: racks[0] ?? null, after: racks[1] ?? null, each: sharedEach(racks) };
}

type ValueSet = NonNullable<Environment["sets"]>[number];
const FEWEST = /^min(imum)?(_|$)/;
const MOST = /^max(imum)?(_|$)/;
const NOT_A_COUNT = /concurrency|executions/;

/** The parts that scale between other bounds with the values of an environment. */
export function withValues(
  scales: readonly Scales[],
  sets: readonly ValueSet[],
): { before: Scales; after: Scales }[] {
  return scales.flatMap((s) => {
    const mine = sets.filter((v) => {
      const about = v.scales ?? v.address;
      return about === s.address || s.members.includes(about);
    });
    let { low, high } = s;
    for (const v of mine) {
      const setting = v.attribute?.split(".").pop() ?? "";
      const value = Number(v.value);
      if (!v.value || !Number.isFinite(value) || NOT_A_COUNT.test(setting)) continue;
      if (FEWEST.test(setting)) low = value;
      else if (MOST.test(setting)) high = value;
    }
    if (low === s.low && high === s.high) return [];
    const now = s.now === null || s.now === undefined ? s.now : Math.max(low, s.now);
    return [
      { before: s, after: { ...s, low, high, now: high && now ? Math.min(high, now) : now } },
    ];
  });
}

/* ---------- Moving through the time ---------- */

export interface Told {
  event: ScaleEvent;
  track: ScaleTrack;
}

/** Every change of the load that was played, in time order. */
export function toldOf(timeline: Timeline | null | undefined): Told[] {
  return (timeline?.scaling ?? [])
    .flatMap((track) => track.events.map((event) => ({ event, track })))
    .sort(
      (a, b) =>
        a.event.at_s - b.event.at_s ||
        // Nodes come because pods had no place, so the pods are told first.
        Number(a.event.reason === "room") - Number(b.event.reason === "room") ||
        a.track.address.localeCompare(b.track.address),
    );
}

/** How long a change is still "just now" on a map: a point of the charts. */
export const latelyOf = (t: Timeline): number =>
  Math.max(t.profile.step_s, t.profile.duration_s / 288);

export interface Stop {
  at: number;
  told: Told[];
}

/** Moments to stop at: each change, those close together as one when there are many. */
export function stopsOf(told: readonly Told[], span: number, most = 80): Stop[] {
  const join = (gap: number): Stop[] => {
    const out: Stop[] = [];
    for (const t of told) {
      const last = out.at(-1);
      if (last && t.event.at_s - last.at <= gap) last.told.push(t);
      else out.push({ at: t.event.at_s, told: [t] });
    }
    return out;
  };
  let gap = SMALL;
  let out = join(gap);
  while (out.length > most) {
    gap = Math.max(gap * 2, span / 2000);
    out = join(gap);
  }
  return out;
}

export const nextStop = (stops: readonly Stop[], at: number | null): Stop | null =>
  stops.find((s) => at === null || s.at > at + SMALL) ?? null;

export const lastStop = (stops: readonly Stop[], at: number | null): Stop | null =>
  at === null ? null : (stops.findLast((s) => s.at < at - SMALL) ?? null);

/** What the group costs an hour at a moment, all parts with a price together. */
export function hourlyAt(timeline: Timeline, at: number): number | null {
  let sum = 0;
  let known = false;
  for (const track of timeline.scaling) {
    if (track.usd_per_hour === null || track.usd_per_hour === undefined) continue;
    known = true;
    sum += present(rackAt(track, at, 0)) * Number(track.usd_per_hour);
  }
  return known ? sum : null;
}

/** The point of the charts a moment falls on. */
export const pointAt = (t: Timeline, at: number): number =>
  Math.max(
    0,
    lastBefore(t.times_s, at, (s) => s),
  );

/**
 * The load of a moment in the shape of the usual one, so that every view draws it the same way:
 * each hop carries what its actions send then, and each part is as full as it was then. Its peak
 * factor is 1, since the moment is what it is.
 */
export function loadAt(load: LoadResult, t: Timeline, at: number): LoadResult {
  const i = pointAt(t, at);
  const factor = new Map(
    t.actions.map((a) => {
      const usual = load.actions[a.action] ?? 0;
      return [a.action, usual > 0 ? (a.offered_per_s[i] ?? 0) / usual : 1];
    }),
  );
  const mean = t.profile.mean || 1;
  const usual =
    t.actions.reduce((n, a) => n + (a.offered_per_s[i] ?? 0), 0) /
    Math.max(
      SMALL,
      t.actions.reduce((n, a) => n + (load.actions[a.action] ?? 0), 0),
    );
  const all = Number.isFinite(usual) ? usual : mean;
  const full = new Map<string, number>();
  for (const l of t.limits)
    for (const a of spread(l.address, l.members))
      full.set(a, Math.max(full.get(a) ?? 0, l.use[i] ?? 0));
  const resources = Object.fromEntries(
    Object.entries(load.resources).map(([address, r]) => {
      const use =
        full.get(address) ??
        full.get(address.replace(/\[[^[\]]+\]$/, "")) ??
        (r.peak_utilisation === null ? null : (r.peak_utilisation / (load.peak_factor || 1)) * all);
      const dimensions = r.dimensions.map((d) => ({ ...d, instances: null, at_start: null }));
      return [address, { ...r, dimensions, peak_utilisation: use }];
    }),
  );
  const hops = load.hops.map((h) => {
    const by_action = Object.fromEntries(
      Object.entries(h.by_action).map(([a, v]) => [a, v * (factor.get(a) ?? all)]),
    );
    return {
      ...h,
      by_action,
      per_second: Object.values(by_action).reduce((n, v) => n + v, 0),
    };
  });
  const actions = Object.fromEntries(
    Object.entries(load.actions).map(([a, v]) => [a, v * (factor.get(a) ?? all)]),
  );
  const edges = Object.fromEntries(
    Object.entries(load.edges).map(([id, e]) => {
      const by_action = Object.fromEntries(
        Object.entries(e.by_action).map(([a, v]) => [a, v * (factor.get(a) ?? all)]),
      );
      const sum = Object.values(by_action).reduce((n, v) => n + v, 0);
      const ops_per_second = e.ops_per_second > 0 && sum > 0 ? sum : e.ops_per_second * all;
      const label = e.label.replace(/^[\d.,]+[kM]?/, count(ops_per_second));
      return [id, { ...e, by_action, ops_per_second, label }];
    }),
  );
  return { ...load, peak_factor: 1, actions, resources, hops, edges };
}

/** "At 15:52" */
export const whenText = (t: Timeline, at: number): string => moment(at, t.profile);
