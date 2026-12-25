import type { FlowHop, FlowInput, RequestFlow } from "../api/types";

export interface Range {
  min: number;
  max: number;
  step: number;
}

const nice = (n: number): number => {
  const power = 10 ** Math.floor(Math.log10(n));
  const lead = n / power;
  return (lead <= 1 ? 1 : lead <= 2 ? 2 : lead <= 5 ? 5 : 10) * power;
};

/** How far a slider goes around a number of the load definition: to about four times it. */
export function rangeFor(input: Pick<FlowInput, "default">): Range {
  const d = Math.abs(input.default);
  if (!d) return { min: 0, max: 10, step: 1 };
  if (Number.isInteger(d) && d < 5) return { min: 1, max: Math.max(8, d * 4), step: 1 };
  const step = nice(d / 10);
  const whole = Number.isInteger(d) ? Math.max(1, Math.round(step)) : step;
  return { min: whole, max: Math.ceil((d * 4) / whole) * whole, step: whole };
}

/** Rates as people say them: 4, 0.25, 1,200. */
export function rateText(n: number): string {
  if (n >= 100) return Math.round(n).toLocaleString("en-US");
  if (n >= 10) return String(Math.round(n * 10) / 10);
  return String(Math.round(n * 100) / 100);
}

/** What is over its limit, or what is closest to it, leaving out the way in. */
export function pressure(flow: RequestFlow): { over: FlowHop[]; closest: FlowHop | null } {
  const byId = new Map(flow.hops.map((h) => [h.id, h]));
  const over = flow.over.flatMap((id) => byId.get(id) ?? []);
  const rest = flow.hops
    .filter((h) => h.used !== null)
    .sort((a, b) => (b.used ?? 0) - (a.used ?? 0));
  return { over, closest: rest[0] ?? null };
}

/** A part's name without its deployment, for where that stands beside it anyway. */
export function plainLabel(hop: Pick<FlowHop, "label" | "deployment">): string {
  return hop.deployment && hop.label.endsWith(` in ${hop.deployment}`)
    ? hop.label.slice(0, -` in ${hop.deployment}`.length)
    : hop.label;
}

/** The deployment and cloud the action comes in through. */
export const entryOf = (flow: RequestFlow): FlowHop | null =>
  flow.hops.find((h) => h.kind === "resource") ?? null;
