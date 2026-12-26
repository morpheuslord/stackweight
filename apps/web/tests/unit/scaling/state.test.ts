import { describe, expect, it } from "vitest";
import type { ScaleEvent, Scales, ScaleTrack } from "@/lib/api/types";
import { scales } from "@/lib/mocks/history/scaling";
import {
  atRest,
  changeText,
  comparedOf,
  costText,
  countText,
  doneText,
  eachOf,
  eventText,
  isFull,
  nameOf,
  peakWords,
  rackAt,
  rackWords,
  slotsOf,
  stopsOf,
  togetherOf,
  togetherWords,
  way,
  withValues,
  type Rack,
} from "@/lib/scaling";

const event = (more: Partial<ScaleEvent>): ScaleEvent => ({
  at_s: 100,
  before: 3,
  after: 5,
  reason: "rule",
  text: "CPU 84% over 60%",
  at_most: false,
  done_s: 220,
  ...more,
});

const track: ScaleTrack = {
  address: "aws_autoscaling_group.api",
  members: [],
  unit: "instances",
  by: "target tracking",
  usd_per_hour: "0.1",
  // at, low, high, ready, starting, draining, waiting, warm, failed
  phases: [
    [0, 2, 5, 3, 0, 0, 0, 0, 0],
    [100, 2, 5, 3, 2, 0, 0, 0, 0],
    [220, 2, 5, 5, 0, 0, 0, 0, 0],
    [900, 2, 5, 4, 0, 1, 0, 0, 0],
    [1020, 2, 5, 4, 0, 0, 0, 0, 0],
  ],
  events: [event({ at_most: true }), event({ at_s: 900, before: 5, after: 4, done_s: 1020 })],
};

const rack = (more: Partial<Rack>): Rack => ({ ...rackAt(track, 0), ...more });
const group = (more: Partial<Scales> = {}): Scales => ({
  ...scales("aws_autoscaling_group.api", {
    unit: "instances",
    by: "target tracking",
    now: 3,
    low: 2,
    high: 8,
    triggers: [],
  }),
  ...more,
});
const states = (r: Rack) => slotsOf(r).slots.map((parts) => parts.map((p) => p.state).join("+"));

describe("a rack at a moment", () => {
  it("follows the played load from phase to phase", () => {
    expect(states(rackAt(track, 50))).toEqual(["ready", "ready", "ready", "room", "room"]);
    expect(states(rackAt(track, 150))).toEqual(["ready", "ready", "ready", "starting", "starting"]);
    expect(states(rackAt(track, 950))).toEqual(["ready", "ready", "ready", "ready", "draining"]);
  });

  it("grows until the last new one is ready, and shrinks until the last one is gone", () => {
    expect(way(rackAt(track, 50))).toBeNull();
    expect(way(rackAt(track, 219))).toBe("up");
    expect(way(rackAt(track, 230))).toBeNull();
    expect(way(rackAt(track, 900))).toBe("down");
    expect(way(rackAt(track, 1030))).toBeNull();
  });

  it("is at its most as soon as the last ones are asked for", () => {
    expect(isFull(rackAt(track, 50))).toBe(false);
    expect(isFull(rackAt(track, 150))).toBe(true);
    expect(isFull(rack({ low: 3, high: 3 }))).toBe(false);
    expect(isFull(rack({ high: null }))).toBe(false);
  });

  it("says in words what the slots show", () => {
    expect(rackWords(rackAt(track, 150))).toBe("3 instances, 2 starting, the most it may have");
    expect(rackWords(rackAt(track, 950))).toBe(
      "4 instances, 1 finishing their requests, fewest 2, most 5",
    );
    expect(rackWords(rack({ waiting: 1, failed: 1, high: null }))).toContain(
      "1 waiting for a place, 1 not working, fewest 2, no limit",
    );
    expect(rackWords(atRest(group({ now: null })))).toBe("scales, 2 to 8 instances");
  });
});

describe("slots", () => {
  it("stand for one instance up to twelve, then for as many as it takes", () => {
    expect([12, 13, 24, 60, 61, 400, 4000].map((n) => eachOf(n))).toEqual([
      1, 2, 2, 5, 10, 50, 500,
    ]);
  });

  it("are divided when one of them holds two states", () => {
    const { each, slots } = slotsOf(rack({ ready: 3, starting: 1, low: 2, high: 24 }));
    expect(each).toBe(2);
    expect(slots[1]).toEqual([
      { state: "ready", from: 0, to: 0.5 },
      { state: "starting", from: 0.5, to: 1 },
    ]);
  });

  it("always leave room for one more where nothing limits it", () => {
    const open = slotsOf(rack({ ready: 3, high: null }));
    expect(open.open).toBe(true);
    expect(open.slots).toHaveLength(4);
  });

  it("are the same size on both sides of a comparison", () => {
    const { each, before, after } = comparedOf(group(), group({ high: 40 }));
    expect(each).toBe(5);
    expect(before && slotsOf(before, each).slots).toHaveLength(2);
    expect(after && slotsOf(after, each).slots).toHaveLength(8);
    expect(comparedOf(null, group()).before).toBeNull();
  });
});

describe("words for a change", () => {
  it("name the count, the reason and the cost", () => {
    const e = event({ usd_per_hour: "0.192", at_most: true });
    expect(eventText(e, "api")).toBe("api 3 to 5, the most: CPU 84% over 60%, +$0.19 an hour");
    expect(changeText(e)).toBe("+2");
    expect(changeText(event({ before: 5, after: 4 }))).toBe("\u22121");
    expect(costText(event({ usd_per_hour: "-0.004" }))).toBe("\u2212under $0.01 an hour");
    expect(costText(event({ usd_per_hour: null }))).toBe("");
  });

  it("say how long it takes, and nothing for one that never ends", () => {
    expect(doneText(event({}))).toBe("ready after 2 min");
    expect(doneText(event({ before: 5, after: 3 }))).toBe("gone after 2 min");
    expect(doneText(event({ done_s: null }))).toBe("");
    expect(doneText(event({ done_s: 100 + 7200 }))).toBe("over 2 h");
  });

  it("write counts with as many digits as they need", () => {
    expect([1, 1.46, 99.96, 1200].map(countText)).toEqual(["1", "1.5", "100", "1,200"]);
    expect(nameOf("kubernetes.kubernetes_deployment.shop/search")).toBe("search");
    expect(nameOf('aws_ecs_service.web["eu"]')).toBe("web");
  });
});

describe("stops", () => {
  it("are one for each moment, and fewer when there would be too many", () => {
    const told = Array.from({ length: 300 }, (_, i) => ({ event: event({ at_s: i * 60 }), track }));
    expect(stopsOf(told.slice(0, 10), 18_000)).toHaveLength(10);
    const few = stopsOf(told, 18_000);
    expect(few.length).toBeLessThanOrEqual(80);
    expect(few.flatMap((s) => s.told)).toHaveLength(300);
  });
});

describe("the values of an environment", () => {
  const set = (attribute: string, value: string, more: object = {}) => ({
    address: "aws_autoscaling_group.api",
    attribute,
    value,
    now: null,
    scales: null,
    ...more,
  });

  it("move the bounds, and the count with them", () => {
    const [found] = withValues([group()], [set("min_size", "4"), set("max_size", "12")]);
    expect(found?.after).toMatchObject({ low: 4, high: 12, now: 4 });
    expect(found?.before).toMatchObject({ low: 2, high: 8, now: 3 });
  });

  it("count for the part that a rule scales, wherever the setting is", () => {
    const rule = set("spec.maxReplicas", "9");
    expect(withValues([group()], [rule])).toEqual([]);
    const target = set("max_capacity", "20", {
      address: "aws_appautoscaling_target.api",
      scales: "aws_autoscaling_group.api",
    });
    expect(withValues([group()], [target])[0]?.after.high).toBe(20);
  });

  it("leave out what is no bound, or the same", () => {
    expect(withValues([group()], [set("maximum_concurrency", "50"), set("max_size", "8")])).toEqual(
      [],
    );
    expect(withValues([group()], [set("max_size", "")])).toEqual([]);
  });
});

describe("at rest, for the load at the peak", () => {
  const peak = { count: 6, atStart: 2.1 };

  it("shows what scaling adds, beside those it starts with", () => {
    const r = atRest(group(), peak);
    expect(states(r)).toEqual([
      ...Array<string>(3).fill("ready"),
      ...Array<string>(3).fill("added"),
      ...Array<string>(2).fill("room"),
    ]);
    expect(rackWords(r)).toBe("3 instances, 3 more by the peak, fewest 2, most 8");
    expect(isFull(r)).toBe(false);
    expect(isFull(atRest(group(), { count: 8, atStart: null }))).toBe(true);
  });

  it("says nothing of a peak that needs no more", () => {
    expect(atRest(group(), { count: 2, atStart: null }).added).toBe(0);
    expect(atRest(group()).added).toBe(0);
    expect(peakWords([{ scales: group(), track: null, peak: null }])).toBe("");
  });

  it("says in words with how many, and what it is without them", () => {
    expect(peakWords([{ scales: group(), track: null, peak }])).toBe(
      "with the 6 instances it scales to, 210% with the 3 it starts with",
    );
  });
});

describe("a folded frame", () => {
  const pods = group({ address: "search", unit: "pods", now: 4, low: 2, high: 20 });
  const reads = group({ address: "table", unit: "read units", now: 40, low: 40, high: 400 });
  const part = (s: Scales, t: ScaleTrack | null = null) => ({ scales: s, track: t });

  it("adds up what comes in whole instances, and counts every part once", () => {
    const api = part(group());
    const all = togetherOf([api, api, part(pods), part(reads)], null);
    expect(all).toMatchObject({ parts: 3, up: null, down: null });
    expect(all?.rack).toMatchObject({ unit: "instances", ready: 7, low: 4, high: 28 });
    expect(all && togetherWords(all)).toBe("3 parts scale: 7 instances, fewest 4, most 28");
  });

  it("shows both ways when one part grows while another shrinks", () => {
    const less: ScaleTrack = {
      ...track,
      address: "b",
      events: [event({ at_s: 140, before: 3, after: 2, done_s: 300 })],
    };
    const all = togetherOf([part(group(), track), part(pods, less)], 150);
    expect(all).toMatchObject({ up: 2, down: 1 });
    expect(all?.rack?.starting).toBe(4);
  });

  it("shows the direction of what can't be counted with them", () => {
    const table: ScaleTrack = { ...track, unit: "read units" };
    const all = togetherOf([part(reads, table)], 150);
    expect(all).toMatchObject({ rack: null, parts: 1, up: 0, down: null });
  });
});
