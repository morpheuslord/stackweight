import type { Band } from "./types";

/** Utilisation band. Boundaries are inclusive in the middle band: 0.6 and 0.9 are both mid. */
export function bandOf(utilisation: number): Band {
  if (utilisation < 0.6) return "low";
  if (utilisation <= 0.9) return "mid";
  return "high";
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
