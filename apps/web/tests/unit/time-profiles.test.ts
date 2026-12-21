import { describe, expect, it } from "vitest";
import { HOURS, profileFor, profileId, TIME_PROFILES } from "@/lib/scenario/timeProfiles";

describe("time profiles", () => {
  it("scales each named shape to 24 values that average 1.0", () => {
    for (const shape of TIME_PROFILES) {
      const values = profileFor(shape.id) ?? [];
      expect(values).toHaveLength(HOURS);
      expect(values.reduce((s, v) => s + v, 0) / HOURS).toBeCloseTo(1, 9);
      expect(profileId(values)).toBe(shape.id);
    }
  });

  it("treats no profile as flat and other values as custom", () => {
    expect(profileFor("")).toBeNull();
    expect(profileId(null)).toBe("");
    expect(profileId(Array.from({ length: HOURS }, () => 1))).toBe("custom");
  });
});
