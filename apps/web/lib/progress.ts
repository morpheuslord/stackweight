/**
 * Progress of a running calculation: which step, how much is done, and the time left.
 * Mirrors the core's stackweight.progress so the browser, the CLI and the server word it the
 * same way ("Load sweep: point 7 of 20, about 12 s left").
 */

export type CalcStep = "queued" | "scenario" | "load" | "saturation" | "pricing" | "sweep";

export interface CalcProgress {
  step: CalcStep;
  /** Plain words for the step, such as "Load sweep: point 7 of 20". */
  message: string;
  /** Fraction of the whole calculation done, 0 to 1; null while unknown. */
  fraction: number | null;
  /** Steps done in `step`, when it has several. */
  done: number | null;
  total: number | null;
  /** Estimated seconds left; null while there is too little to go on. */
  eta_seconds: number | null;
}

export const STEP_LABELS: Record<CalcStep, string> = {
  queued: "Waiting for an evaluation worker",
  scenario: "Applying the scenario",
  load: "Routing the load",
  saturation: "Finding saturation points",
  pricing: "Pricing",
  sweep: "Load sweep",
};

const UNITS: Partial<Record<CalcStep, string>> = {
  saturation: "check",
  pricing: "resource",
  sweep: "point",
};

/** A time left under this is not worth showing. */
export const MIN_SHOWN_SECONDS = 2;

/** Words for a step with its counts: "Load sweep: point 7 of 20", "Pricing: 312 of 500 resources". */
export function describeStep(step: CalcStep, done: number, total: number): string {
  const label = STEP_LABELS[step];
  const unit = UNITS[step];
  if (!unit || total <= 1) return label;
  if (step === "pricing") return `${label}: ${String(done)} of ${String(total)} resources`;
  return `${label}: ${unit} ${String(Math.min(done + 1, total))} of ${String(total)}`;
}

/** "about 12 s left" or "about 3 min left"; null when unknown or under 2 s. */
export function formatEta(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return null;
  if (seconds < MIN_SHOWN_SECONDS) return null;
  if (seconds < 10) return `about ${String(Math.round(seconds))} s left`;
  if (seconds < 60) return `about ${String(Math.max(10, 5 * Math.round(seconds / 5)))} s left`;
  return `about ${String(Math.round(seconds / 60))} min left`;
}

/** The whole line: "Load sweep: point 7 of 20, about 12 s left". */
export function progressText(p: CalcProgress): string {
  const eta = formatEta(p.eta_seconds);
  return eta ? `${p.message}, ${eta}` : p.message;
}

/** Whole percent done, or null while unknown. */
export function percentDone(p: CalcProgress | null | undefined): number | null {
  if (!p || p.fraction === null) return null;
  return Math.round(Math.min(1, Math.max(0, p.fraction)) * 100);
}

/**
 * Estimates the time left from elapsed time and the fraction done. The rate is smoothed with
 * an exponential moving average so one slow step does not make the estimate jump.
 */
export class EtaEstimator {
  private readonly start: number;
  private rate: number | null = null;

  constructor(
    private readonly clock: () => number = () => performance.now() / 1000,
    private readonly smoothing = 0.3,
    private readonly minFraction = 0.02,
    private readonly minElapsed = 0.5,
  ) {
    this.start = clock();
  }

  /** Seconds left at `fraction` done, or null while there is too little to go on. */
  update(fraction: number): number | null {
    const elapsed = this.clock() - this.start;
    if (fraction >= 1) return 0;
    if (fraction < this.minFraction || elapsed < this.minElapsed || elapsed <= 0) return null;
    const rate = fraction / elapsed;
    this.rate = this.rate === null ? rate : this.rate + this.smoothing * (rate - this.rate);
    return this.rate > 0 ? (1 - fraction) / this.rate : null;
  }
}

/** Steps of a calculation and their share of its run time, as the core weighs them. */
export const STEP_WEIGHTS: Record<Exclude<CalcStep, "queued">, number> = {
  scenario: 0.3,
  load: 0.5,
  saturation: 0.2,
  pricing: 0.5,
  sweep: 1,
};
