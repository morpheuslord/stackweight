import type { Branch, ChartMetric, ChartPoint } from "../api/types";
import { dollars, users } from "./format";

/** Geometry of the chart over the scan list. Pure, so it can be tested without a browser. */

export interface Placed extends ChartPoint {
  x: number;
  y: number;
  main: boolean;
  text: string;
  /** Where the value is printed; null when there is no room for it. */
  label: { x: number; y: number } | null;
}

export interface ChartDrawing {
  points: Placed[];
  /** The main line as steps: a price stays until something changes it. */
  mainPath: string;
  branches: { name: string; path: string; label: { x: number; y: number; end: boolean } | null }[];
  ticks: { value: number; y: number; text: string }[];
  need: { y: number; label: { x: number; end: boolean } } | null;
  /** Points are too close for dots and numbers on each. */
  dense: boolean;
  /** Points whose number is printed on the axis. */
  axis: { x: number; text: string }[];
}

interface Box {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

const SIGN = { load: "L", prices: "$", update: "?", settings: "D", scan: "" } as const;
export const MARGIN = { left: 46, right: 26, top: 40, bottom: 30 };

/** Three or four round values that cover the range. */
export function niceTicks(low: number, high: number, wanted = 3): number[] {
  const span = Math.max(high - low, Math.abs(high) * 0.02, 1);
  const raw = span / wanted;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 3, 5, 10].map((m) => m * power).find((s) => span / s <= wanted) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(low / step) * step; v <= high + step * 1e-6; v += step)
    out.push(Math.round(v * 100) / 100);
  return out;
}

const hit = (a: Box, b: Box) => a.x0 < b.x1 && a.x1 > b.x0 && a.y0 < b.y1 && a.y1 > b.y0;

export function drawChart(
  all: ChartPoint[],
  branches: Pick<Branch, "name" | "from" | "merged_into" | "merged_number">[],
  size: { width: number; height: number },
  metric: ChartMetric,
  needs: number | null,
  mainBranch = "main",
): ChartDrawing {
  const known = all.filter((p): p is ChartPoint & { value: number } => p.value !== null);
  const values = known.map((p) => p.value);
  if (metric === "load" && needs) values.push(needs);
  const max = Math.max(...values, 1);
  const min = metric === "load" ? 0 : Math.min(...values);
  const pad = metric === "load" ? 0 : Math.max((max - min) * 0.12, max * 0.01);
  const low = Math.max(0, min - pad);
  const high = max + (metric === "load" ? max * 0.06 : (max - min) * 0.02);
  const { left, right, top, bottom } = MARGIN;
  const inner = Math.max(10, size.width - left - right);
  const gap = known.length > 1 ? inner / (known.length - 1) : 0;
  const x = (i: number) => (known.length > 1 ? left + gap * i : left + inner / 2);
  const y = (v: number) =>
    top + (size.height - top - bottom) * (1 - (v - low) / Math.max(high - low, 1e-9));
  const say = (v: number) => (metric === "load" ? users(v) : dollars(v));
  const dense = gap > 0 && gap < 16;

  const points: Placed[] = known.map((p, i) => ({
    ...p,
    x: x(i),
    y: y(p.value),
    main: p.branch === mainBranch,
    text: say(p.value),
    label: null,
  }));
  const main = points.filter((p) => p.main);
  const mainPath = main
    .map((p, i) => (i ? `H${fix(p.x)}V${fix(p.y)}` : `M${fix(p.x)} ${fix(p.y)}`))
    .join("");

  // What a number may not cover: the main line's flat runs and climbs, and other numbers.
  const taken: Box[] = [];
  main.forEach((p, i) => {
    const before = main[i - 1];
    if (!before) return;
    taken.push({ x0: before.x + 6, x1: p.x, y0: before.y - 1.5, y1: before.y + 1.5 });
    taken.push({
      x0: p.x - 1.5,
      x1: p.x + 1.5,
      y0: Math.min(before.y, p.y),
      y1: Math.max(before.y, p.y),
    });
  });
  const mainAt = (px: number): number | null => {
    let v: number | null = null;
    for (const p of main) if (p.x <= px) v = p.y;
    return v;
  };
  const boxOf = (px: number, py: number, text: string): Box => {
    const half = text.length * 3.1 + 1;
    return { x0: px - half, x1: px + half, y0: py - 9, y1: py + 1 };
  };
  // The ends, the highest and the lowest come first; then everything that still fits.
  const rank = (p: Placed): number =>
    p === main.at(-1) || p === main[0]
      ? 0
      : p.value === max || p.value === min
        ? 1
        : p.main
          ? 2
          : 3;
  const print = points.filter((p) => p.kind === "scan").sort((a, b) => rank(a) - rank(b));
  for (const p of print) {
    if (dense && rank(p) > 1) continue;
    const i = main.indexOf(p);
    const earlier = main[i - 1];
    const level = p.main ? (earlier?.y ?? p.y) : (mainAt(p.x) ?? p.y);
    const above = p.main ? p.y <= level : p.y < level - 0.5;
    const spots = [p.y - 11, p.y + 19];
    for (const ly of above ? spots : spots.reverse()) {
      const box = boxOf(p.x, ly, p.text);
      if (box.y0 < 0 || box.y1 > size.height - bottom + 4) continue;
      if (taken.some((t) => hit(t, box))) continue;
      taken.push(box);
      p.label = { x: p.x, y: ly };
      break;
    }
  }

  const lines = branches
    .filter((b) => b.name !== mainBranch)
    .map((b) => {
      const own = points.filter((p) => p.branch === b.name && p.kind === "scan");
      const start = points.find((p) => p.ref === b.from);
      const end = points.find((p) => p.kind === "scan" && p.number === b.merged_number);
      const route = [...(start ? [start] : []), ...own, ...(end ? [end] : [])];
      return { name: b.name, own, merged: Boolean(end), route };
    })
    .filter((b) => b.own.length > 0 && b.route.length > 1)
    .map((b) => {
      let label: { x: number; y: number; end: boolean } | null = null;
      if (!dense) {
        const last = b.own.at(-1);
        const first = b.own[0];
        const tries: { x: number; y: number; end: boolean }[] = [];
        if (last?.label && !b.merged)
          tries.push({ x: last.x + last.text.length * 3.4 + 6, y: last.label.y, end: false });
        for (const p of [first, last])
          if (p?.label) {
            const up = p.label.y < p.y;
            tries.push({ x: p.x, y: p.label.y + (up ? -14 : 13), end: true });
          }
        const wide = b.name.length * 5.6;
        label =
          tries.find((t) => {
            const box: Box = t.end
              ? { x0: t.x - wide / 2, x1: t.x + wide / 2, y0: t.y - 8, y1: t.y + 2 }
              : { x0: t.x, x1: t.x + wide, y0: t.y - 8, y1: t.y + 2 };
            if (box.x0 < left || box.x1 > size.width || box.y0 < 0) return false;
            if (box.y1 > size.height - bottom || taken.some((o) => hit(o, box))) return false;
            taken.push(box);
            return true;
          }) ?? null;
      }
      return {
        name: b.name,
        path: b.route.map((p, i) => `${i ? "L" : "M"}${fix(p.x)} ${fix(p.y)}`).join(""),
        label,
      };
    });

  const need =
    metric === "load" && needs
      ? {
          y: y(needs),
          label: ((): { x: number; end: boolean } => {
            const wide = 150;
            for (let px = left + 8; px < size.width - right - wide; px += 14) {
              const box: Box = { x0: px, x1: px + wide, y0: y(needs) - 17, y1: y(needs) - 4 };
              if (!taken.some((t) => hit(t, box))) return { x: px, end: false };
            }
            return { x: size.width - right, end: true };
          })(),
        }
      : null;

  // Scan 300 needs more room below the line than scan 3.
  const digits = String(Math.max(0, ...known.map((p) => p.number ?? 0))).length;
  const every = Math.max(1, Math.ceil(Math.max(26, digits * 7 + 16) / Math.max(gap, 0.01)));
  return {
    points,
    mainPath,
    branches: lines,
    ticks: niceTicks(low, high).map((v) => ({ value: v, y: y(v), text: say(v) })),
    need,
    dense,
    axis: points
      .filter((_, i) => known.length < 2 || i % every === 0)
      .map((p) => ({
        x: p.x,
        text:
          p.number === null ? SIGN[p.kind] : `${size.width < 560 ? "" : "#"}${String(p.number)}`,
      })),
  };
}

const fix = (n: number): string => String(Math.round(n * 10) / 10);
