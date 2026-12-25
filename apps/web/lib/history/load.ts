import type { Capacity, Limit, LoadFix, LoadScene } from "../api/types";
import { bandOf } from "../lenses/bands";
import type { Band } from "../lenses/types";

export const keyOf = (l: Pick<Limit, "address" | "dimension">): string =>
  `${l.address}|${l.dimension}`;

/** How full, in whole percent. */
export const pct = (used: number): number => Math.round(used * 100);

/** The band as elsewhere in the app: by the percentage a person reads. */
export const band = (used: number): Band => bandOf(pct(used) / 100);

export interface LimitPair {
  key: string;
  label: string;
  title: string;
  address: string;
  before: Limit | null;
  after: Limit | null;
}

/** Both sides of every limit, the fullest on either side first. */
export function limitPairs(scene: Pick<LoadScene, "before" | "after">): LimitPair[] {
  const out = new Map<string, LimitPair>();
  for (const [side, cap] of [
    ["before", scene.before],
    ["after", scene.after],
  ] as const)
    for (const l of cap.limits) {
      const key = keyOf(l);
      const have = out.get(key) ?? {
        key,
        label: l.label,
        title: l.title,
        address: l.address,
        before: null,
        after: null,
      };
      out.set(key, { ...have, [side]: l });
    }
  const top = (p: LimitPair) => Math.max(p.before?.used ?? 0, p.after?.used ?? 0);
  return [...out.values()].sort((a, b) => top(b) - top(a));
}

export interface Stair {
  fix: LoadFix;
  /** The fullest limit of the system once this correction is in. */
  worst: Limit | null;
}

/** The fullest limit of the whole system after each correction, starting from the old side. */
export function stairs(scene: LoadScene): Stair[] {
  const now = new Map(scene.before.limits.map((l) => [keyOf(l), l]));
  return scene.fixes.map((fix) => {
    const kept = new Set(fix.after.map(keyOf));
    for (const l of fix.before) if (!kept.has(keyOf(l))) now.delete(keyOf(l));
    for (const l of fix.after) now.set(keyOf(l), l);
    const worst = [...now.values()].sort((a, b) => b.used - a.used)[0] ?? null;
    return { fix, worst };
  });
}

/** Whether a limit belongs to a resource; `x` and `x[*]` stand for every instance of `x`. */
export function covers(limit: string, address: string): boolean {
  const group = `${limit.replace(/\[\*\]$/, "")}[`;
  // `x[0]#disk` is a part of `x[0]`, with limits of its own.
  return limit === address || (address.startsWith(group) && !address.includes("#"));
}

/** The fullest limit of one resource. */
export function limitFor(cap: Capacity, address: string): Limit | null {
  return (
    cap.limits.filter((l) => covers(l.address, address)).sort((a, b) => b.used - a.used)[0] ?? null
  );
}

const hour = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;

/** "over its limit from 16:00 to 00:00", for a limit through a day of 24 shares of the peak. */
export function hoursText(day: number[], used: number): string {
  const over = day.map((m, i) => (m * used > 1 ? i : -1)).filter((i) => i >= 0);
  const first = over[0];
  const last = over.at(-1);
  if (first === undefined || last === undefined)
    return used > 1 ? "over its limit only at the busiest moment" : "never over its limit";
  if (over.length === day.length) return "over its limit all day";
  if (last - first + 1 === over.length)
    return `over its limit from ${hour(first)} to ${hour(last + 1)}`;
  return `over its limit ${String(over.length)} hours a day`;
}

/** "db primary, writes per second". */
export const limitWords = (l: Pick<Limit, "label" | "title">): string => `${l.label}, ${l.title}`;
