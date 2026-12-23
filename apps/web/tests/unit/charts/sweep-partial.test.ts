import { describe, expect, it } from "vitest";
import { mockSource } from "@/lib/api/mock-source";
import type { Sweep } from "@/lib/api/types";
import { withSweep } from "@/lib/scenario/useScenarioEditor";
import { baseline, evaluation } from "../../fixtures";

const coarse: Sweep = {
  driver: "users",
  base_value: 1000,
  scales: [0.1, 2.5, 5],
  series: [],
  monthly_cost: [1, 2, 3],
};

describe("partial sweeps", () => {
  const base = { ...evaluation, sweep_status: "not_requested" as const };

  it("draws the first points while the rest are computed", () => {
    const out = withSweep(base, { data: undefined, isError: false, partial: coarse });
    expect(out?.sweep_status).toBe("partial");
    expect(out?.load.sweep).toBe(coarse);
  });

  it("is pending before any point arrives, and done once the whole sweep is in", () => {
    expect(withSweep(base, { data: undefined, isError: false, partial: null })?.sweep_status).toBe(
      "pending",
    );
    const done = withSweep(base, { data: evaluation, isError: false, partial: coarse });
    expect(done?.sweep_status).toBe("done");
    expect(done?.load.sweep?.scales).toHaveLength(20);
  });

  it("the mock source reports the coarse points before it answers", async () => {
    const partials: Sweep[] = [];
    const steps: string[] = [];
    const out = await mockSource.evaluate("scan_14", baseline.id, baseline, {
      sweep: true,
      onProgress: (p) => steps.push(p.step),
      onPartialSweep: (s) => partials.push(s),
    });
    expect(partials).toHaveLength(1);
    const first = partials[0];
    const all = out.load.sweep;
    expect(first?.scales).toHaveLength(5);
    expect(first?.scales[0]).toBe(all?.scales[0]);
    expect(first?.scales.at(-1)).toBe(all?.scales.at(-1));
    expect(steps).toContain("sweep");
  }, 20_000);
});
