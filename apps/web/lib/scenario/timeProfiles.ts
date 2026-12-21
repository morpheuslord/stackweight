/**
 * Named shapes for a scenario's time profile. The server takes 24 hourly multipliers of
 * average load whose mean is 1.0; a named shape is scaled to that mean before it is sent.
 */

export const HOURS = 24;

export interface TimeProfileShape {
  id: string;
  label: string;
  /** Relative load at an hour, 0 to 23; any positive scale. */
  at: (hour: number) => number;
}

export const TIME_PROFILES: readonly TimeProfileShape[] = [
  {
    id: "evening_peak",
    label: "Evening peak",
    at: (hour) => 0.25 + 0.75 * Math.exp(-((hour - 21) ** 2) / 8),
  },
  {
    id: "business_hours",
    label: "Business hours",
    at: (hour) => 0.2 + 0.8 * Math.exp(-((hour - 13) ** 2) / 18),
  },
];

/** The 24 multipliers of a shape, scaled so they average 1.0. */
export function profileValues(shape: TimeProfileShape): number[] {
  const raw = Array.from({ length: HOURS }, (_, hour) => shape.at(hour));
  const mean = raw.reduce((s, v) => s + v, 0) / HOURS;
  return raw.map((v) => v / mean);
}

/** The id of the named shape a profile matches, "" for flat, or "custom". */
export function profileId(values: readonly number[] | null): string {
  if (!values) return "";
  for (const shape of TIME_PROFILES) {
    const named = profileValues(shape);
    if (values.length === HOURS && values.every((v, h) => Math.abs(v - (named[h] ?? 0)) < 1e-9))
      return shape.id;
  }
  return "custom";
}

/** The multipliers for a shape id, or null for flat or an unknown id. */
export function profileFor(id: string): number[] | null {
  const shape = TIME_PROFILES.find((s) => s.id === id);
  return shape ? profileValues(shape) : null;
}
