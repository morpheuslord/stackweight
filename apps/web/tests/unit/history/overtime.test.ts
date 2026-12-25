import { describe, expect, it } from "vitest";
import type { LoadProfile, Timeline } from "@/lib/api/types";
import {
  fieldValue,
  moment,
  newProfile,
  numbered,
  offered,
  PROFILE_FIELDS,
  PROFILE_KINDS,
  seconds,
  spell,
  whenFound,
  withField,
} from "@/lib/overtime";
import { evaluation } from "../../fixtures";
import { timelineMock } from "@/lib/mocks/timeline";

const profile = (kind: Timeline["profile"]["kind"], duration_s: number) =>
  ({ kind, duration_s }) as Timeline["profile"];

describe("load profiles", () => {
  it("reads durations as the definition writes them", () => {
    expect(seconds("90s")).toBe(90);
    expect(seconds("10m")).toBe(600);
    expect(seconds("2h")).toBe(7200);
    expect(seconds("1d")).toBe(86_400);
    expect(seconds(45)).toBe(45);
    expect(seconds("soon")).toBeNull();
    expect(seconds(null)).toBeNull();
  });

  it("starts every shape with its defaults and stores minutes and hours as seconds", () => {
    for (const kind of PROFILE_KINDS) {
      const p = newProfile(kind);
      expect(p.kind).toBe(kind);
      for (const f of PROFILE_FIELDS[kind]) expect(fieldValue(p, f), f.key).toBe(f.value);
    }
    const hold = PROFILE_FIELDS.spike.find((f) => f.key === "hold");
    if (!hold) throw new Error("no hold");
    const p: LoadProfile = withField(newProfile("spike"), hold, 45);
    expect(p.hold).toBe(2700);
    expect(fieldValue(p, hold)).toBe(45);
  });

  it("says moments as a clock for days, else as time since the start", () => {
    expect(moment(19 * 3600 + 40 * 60, profile("day", 86_400))).toBe("19:40");
    expect(moment(86_400 + 3600, profile("week", 7 * 86_400))).toBe("Tue 01:00");
    expect(moment(0, profile("spike", 7200))).toBe("the start");
    expect(moment(1800, profile("spike", 7200))).toBe("30 min in");
    expect(spell(40)).toBe("40 s");
    expect(spell(7800)).toBe("2 h 10 min");
    expect(spell(3 * 86_400)).toBe("3 days");
  });
});

describe("the load played over time", () => {
  const t = timelineMock(evaluation, { kind: "spike", to: 5 }) as Timeline;

  it("numbers what gives in by when it happens", () => {
    const list = numbered(t);
    expect(list.length).toBeGreaterThan(0);
    expect(list.map((x) => x.n)).toEqual(list.map((_, i) => i + 1));
    const times = list.map((x) => x.finding.at_s);
    expect(times).toEqual([...times].sort((a, b) => a - b));
    const first = list[0];
    if (first) expect(whenFound(first.finding, t)).toMatch(/^(From the start|At |\d)/);
  });

  it("adds up what every action asks for, and never serves more than that", () => {
    const { asked, served } = offered(t);
    expect(asked).toHaveLength(t.times_s.length);
    asked.forEach((a, i) => {
      expect(served[i] ?? 0).toBeLessThanOrEqual(a + 1e-6);
    });
    expect(Math.max(...asked) / Math.min(...asked)).toBeCloseTo(5, 0);
  });
});
