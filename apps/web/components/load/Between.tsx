import type { Evaluation } from "@/lib/api/types";
import { duration } from "@/lib/format";

/** How long one action's answers take at one level of load. */
export type Answer = NonNullable<Evaluation["load"]["latency"]>[number];

/** "80 ms to 190 ms", when something on the way is so busy that chance decides. */
export function between(low: number | null | undefined, high: number | null | undefined) {
  return low != null && high != null && high > low ? `${duration(low)} to ${duration(high)}` : null;
}

/** The range below a figure. One figure alone would say more than anybody can know. */
export function Between({ of: l }: { of: Answer | undefined }) {
  const text = between(l?.p95_low_ms, l?.p95_high_ms);
  return text ? <span className="block text-caption font-normal text-ink-3">{text}</span> : null;
}

/** "At the peak 95 of 100 are answered within 120 ms", with the range where there is one. */
export function atPeak(l: Answer | null | undefined): string | null {
  if (!l) return null;
  if (l.p95_ms === null)
    return `At the peak it goes over a limit${l.limited_by.length ? ` (${l.limited_by.join(", ")})` : ""}, so answers get slower and slower`;
  const range = between(l.p95_low_ms, l.p95_high_ms);
  return `At the peak 95 of 100 are answered within ${duration(l.p95_ms)}${range ? `, give or take chance: ${range}` : ""}`;
}
