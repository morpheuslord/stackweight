import { describe, expect, it } from "vitest";
import { evaluate, evaluation } from "../fixtures";

describe("mock evaluator (fixture behaviour the screens rely on)", () => {
  it("prices the baseline near the mockup's figures", () => {
    expect(Math.round(evaluation.estimate.total_monthly)).toBe(897);
    expect(evaluation.estimate.coverage).toMatchObject({
      unpriced: 2,
      priced_with_assumptions: 5,
      free: 19,
    });
    expect(evaluation.load.bottlenecks[0]).toMatchObject({
      address: "aws_db_instance.main",
      dimension: "writes/s",
      saturation_driver_value: 480,
    });
  });

  it("peak factor changes bottlenecks but not monthly total", () => {
    const peak3 = evaluate({
      load_inputs: {
        drivers: { users: 1000, messages_per_user: 1, images_per_user: 1 },
        peak_factor: 3,
        scale: 1,
        definition_set_version_id: null,
        time_profile: null,
      },
    });
    expect(peak3.estimate.total_monthly).toBeCloseTo(evaluation.estimate.total_monthly, 6);
    expect(peak3.load.bottlenecks[0]?.utilisation).toBeGreaterThan(
      evaluation.load.bottlenecks[0]?.utilisation ?? 0,
    );
  });

  it("a variable fill prices log storage and raises coverage", () => {
    const filled = evaluate({
      unknown_fills: { attributes: {}, variables: { log_retention_days: 30 } },
    });
    expect(filled.estimate.coverage.score).toBeGreaterThan(evaluation.estimate.coverage.score);
    expect(filled.estimate.resources["aws_cloudwatch_log_group.app"]?.state).not.toBe("unpriced");
  });

  it("toggling a resource off excludes it and removes its cost and load", () => {
    const off = evaluate({ toggles: { "aws_nat_gateway.main": false } });
    expect(off.estimate.resources["aws_nat_gateway.main"]).toMatchObject({
      state: "excluded",
      monthly: 0,
    });
    expect(off.load.resources["aws_nat_gateway.main"]).toBeUndefined();
    expect(off.estimate.total_monthly).toBeLessThan(evaluation.estimate.total_monthly);
  });

  it("overriding the database class changes its capacity and price", () => {
    const big = evaluate({
      overrides: { "aws_db_instance.main": { instance_class: "db.r6g.large" } },
    });
    expect(big.load.resources["aws_db_instance.main"]?.peak_utilisation).toBeLessThan(0.9);
    expect(big.estimate.total_monthly).toBeGreaterThan(evaluation.estimate.total_monthly);
  });
});
