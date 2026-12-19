import { describe, expect, it } from "vitest";
import { fromPosition, toPosition } from "@/components/drivers/logScale";
import { duplicateScenario } from "@/lib/scenario/duplicate";
import { baseline } from "../fixtures";

describe("scenarios", () => {
  it("duplicate scenario copies overrides", () => {
    const input = {
      ...baseline,
      overrides: { "aws_db_instance.main": { instance_class: "db.r6g.large" } },
    };
    const copy = duplicateScenario(baseline, input, "Bigger database", "scn_new");
    expect(copy).toMatchObject({
      id: "scn_new",
      name: "Bigger database",
      is_baseline: false,
      scan_id: baseline.scan_id,
    });
    expect(copy.overrides).toEqual(input.overrides);
    expect(copy.overrides).not.toBe(input.overrides);
  });
});

describe("log slider scale", () => {
  it("maps decades to equal slider distances", () => {
    expect(toPosition(10, 10, 1_000_000)).toBe(0);
    expect(toPosition(1000, 10, 1_000_000)).toBe(400);
    expect(toPosition(1_000_000, 10, 1_000_000)).toBe(1000);
    expect(fromPosition(400, 10, 1_000_000)).toBe(1000);
  });
});
