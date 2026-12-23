/**
 * MOCK PROGRESS. Plays the steps a server evaluation reports (scenario, load, saturation
 * checks, pricing, sweep points) over a delay, so the progress display can be seen without a
 * server. Only reachable when NEXT_PUBLIC_STACKWEIGHT_MOCK=1.
 */
import {
  describeStep,
  EtaEstimator,
  STEP_WEIGHTS,
  type CalcProgress,
  type CalcStep,
} from "../progress";

type Step = Exclude<CalcStep, "queued">;

export interface MockPlan {
  /** Resources priced, reported in a few chunks. */
  resources: number;
  /** Saturation checks, one per bottleneck pair. */
  checks: number;
  /** Sweep points; 0 for an evaluation without a sweep. */
  sweepPoints: number;
}

interface Tick {
  step: Step;
  done: number;
  total: number;
  /** Relative time this tick takes. */
  cost: number;
}

function ticks(plan: MockPlan): Tick[] {
  const out: Tick[] = [
    { step: "scenario", done: 1, total: 1, cost: STEP_WEIGHTS.scenario },
    { step: "load", done: 1, total: 1, cost: STEP_WEIGHTS.load },
  ];
  for (let i = 1; i <= plan.checks; i++) {
    out.push({
      step: "saturation",
      done: i,
      total: plan.checks,
      cost: STEP_WEIGHTS.saturation / plan.checks,
    });
  }
  const chunks = Math.min(5, plan.resources);
  for (let i = 1; i <= chunks; i++) {
    const done = Math.round((plan.resources * i) / chunks);
    out.push({ step: "pricing", done, total: plan.resources, cost: STEP_WEIGHTS.pricing / chunks });
  }
  for (let i = 1; i <= plan.sweepPoints; i++) {
    out.push({ step: "sweep", done: i, total: plan.sweepPoints, cost: STEP_WEIGHTS.sweep });
  }
  return out;
}

const wait = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason as Error);
      return;
    }
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        reject(signal.reason as Error);
      },
      { once: true },
    );
  });

/**
 * Reports each step of `plan` to `onProgress` over about `totalMs`, with the fraction done
 * and a time left estimated the way the server estimates it.
 */
export async function playProgress(
  plan: MockPlan,
  totalMs: number,
  onProgress: (p: CalcProgress) => void,
  signal?: AbortSignal,
  /** Called after each sweep point with the points done, as the engine's partial report. */
  onSweepPoint?: (done: number) => void,
): Promise<void> {
  const all = ticks(plan);
  const weight = all.reduce((s, t) => s + t.cost, 0) || 1;
  const eta = new EtaEstimator();
  let finished = 0;
  const report = (t: Tick, done: number) => {
    const fraction = Math.min(1, finished / weight);
    onProgress({
      step: t.step,
      message: describeStep(t.step, done, t.total),
      fraction,
      done: t.total > 1 ? done : null,
      total: t.total > 1 ? t.total : null,
      eta_seconds: eta.update(fraction),
    });
  };
  for (const t of all) {
    // Report the step as it starts (point 7 of 20 while the seventh runs), then run it.
    report(t, t.step === "pricing" ? t.done : t.done - 1);
    if (totalMs > 0) await wait((totalMs * t.cost) / weight, signal);
    finished += t.cost;
    if (t.step === "sweep" && onSweepPoint) onSweepPoint(t.done);
  }
}
