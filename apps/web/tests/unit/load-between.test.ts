import { describe, expect, it } from "vitest";
import { atPeak, between, type Answer } from "@/components/load/Between";

const answer = (over: Partial<Answer>): Answer => ({
  action: "view",
  load: "peak",
  per_s: 10,
  idle_ms: 20,
  mean_ms: 40,
  p50_ms: 30,
  p95_ms: 120,
  p99_ms: 200,
  parts: [],
  limited_by: [],
  routes: [],
  complete: true,
  certain: true,
  mean_low_ms: null,
  mean_high_ms: null,
  p95_low_ms: null,
  p95_high_ms: null,
  ...over,
});

describe("response times", () => {
  it("are one figure while it is certain, and a range where chance decides", () => {
    expect(atPeak(answer({}))).toBe("At the peak 95 of 100 are answered within 120 ms");
    const busy = answer({ certain: false, p95_low_ms: 80, p95_high_ms: 190 });
    expect(atPeak(busy)).toBe(
      "At the peak 95 of 100 are answered within 120 ms, give or take chance: 80 ms to 190 ms",
    );
    expect(between(120, 120)).toBeNull();
  });

  it("have no figure over a limit", () => {
    expect(atPeak(answer({ p95_ms: null, limited_by: ["CPU of api"] }))).toBe(
      "At the peak it goes over a limit (CPU of api), so answers get slower and slower",
    );
    expect(atPeak(undefined)).toBeNull();
  });
});
