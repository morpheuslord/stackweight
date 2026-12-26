import type { LoadResult } from "@/lib/api/types";
import type { Band } from "./types";

/** Utilisation band. Boundaries are inclusive in the middle band: 0.6 and 0.9 are both mid. */
export function bandOf(utilisation: number): Band {
  if (utilisation < 0.6) return "low";
  if (utilisation <= 0.9) return "mid";
  return "high";
}

/**
 * The band of each resource that has one. A resource nobody has a capacity figure for is left
 * out: it isn't full, only unknown. One whose limit is zero is full, and is among the bottlenecks.
 */
export function resourceBands(load: Pick<LoadResult, "resources" | "bottlenecks">) {
  const full = new Set(
    load.bottlenecks.filter((b) => b.utilisation === null).map((b) => b.address),
  );
  const out: Record<string, Band> = {};
  for (const [address, r] of Object.entries(load.resources)) {
    if (r.peak_utilisation !== null) out[address] = bandOf(r.peak_utilisation);
    if (full.has(address)) out[address] = "high";
  }
  return out;
}

export const BAND_COLOR: Record<Band, string> = {
  low: "var(--band-low)",
  mid: "var(--band-mid)",
  high: "var(--band-high)",
};

/** The second signal next to colour: solid, single hatch, cross-hatch. */
export const BAND_PATTERN: Record<Band, "solid" | "hatch" | "cross-hatch"> = {
  low: "solid",
  mid: "hatch",
  high: "cross-hatch",
};

export const BAND_LABEL: Record<Band, string> = {
  low: "Under 60%",
  mid: "60 to 90%",
  high: "Over 90%",
};

/** Categorical colour for the nth series (drivers, actions, chart series). */
export function seriesColor(index: number): string {
  return `var(--series-${String((index % 6) + 1)})`;
}
