import { describe, expect, it } from "vitest";
import type {
  Capacity,
  ChartPoint,
  HistoryRow,
  Limit,
  ResourceVersion,
  ScanSummary,
  Step,
} from "@/lib/api/types";
import { bridgeOf, highlights, outside, SHOWN } from "@/lib/history/bridge";
import { drawChart, niceTicks } from "@/lib/history/chart";
import { lineDiff } from "@/lib/history/diff";
import { pressure, rangeFor, rateText } from "@/lib/history/flow";
import { delta, dollars, listed, plural, scanOption, users } from "@/lib/history/format";
import { deltaOf, lastSet, scanBefore } from "@/lib/history/life";
import { covers, hoursText, limitFor, limitPairs, stairs } from "@/lib/history/load";
import { nameProblem } from "@/lib/history/names";
import { railOf } from "@/lib/history/rail";
import { pickSides, sideOf } from "@/lib/history/sides";
import { deploymentNotes } from "@/lib/history/tags";
import { changeBetween, deploymentsOf, sum, totalOf } from "@/lib/mocks/history/engine";
import { branches, branchView, headOf, sharePhoto } from "@/lib/mocks/history/state";
import { mockScans } from "@/lib/mocks/projects";

const scan = (number: number, parents: number[], branch = "main"): HistoryRow => ({
  kind: "scan",
  scan: {
    ...(mockScans[0] as ScanSummary),
    id: `s${String(number)}`,
    number,
    branch,
    parents: parents.map((p) => `s${String(p)}`),
  },
  delta_usd: 0,
  headline: "",
  total_usd: 1,
  comparison: "ready",
});
const event = (id: string): HistoryRow => ({
  kind: "prices",
  id,
  at: "",
  title: "",
  detail: "",
  by: "",
  delta_usd: 1,
});

describe("money and numbers in the history", () => {
  it("never shows a missing price as $0", () => {
    expect(dollars(null)).toBe("not priced");
    expect(delta(null)).toEqual({ text: "not priced", tone: "open" });
    expect(delta(0)).toEqual({ text: "$0", tone: "zero" });
  });

  it("marks a rise and a saving, with a real minus sign", () => {
    expect(delta(35)).toEqual({ text: "+$35", tone: "up" });
    expect(delta(-107)).toEqual({ text: "−$107", tone: "down" });
    expect(delta(0.42).text).toBe("+$0.42");
  });

  it("rounds users held, since a limit isn't known to the single user", () => {
    expect(users(1409.6)).toBe("1,410");
    expect(users(48)).toBe("48");
    expect(users(null)).toBe("not known");
  });

  it("lists names and counts in plain words", () => {
    expect(listed(["a", "b", "c"])).toBe("a, b and c");
    expect(listed(["a", "b", "c", "d", "e"])).toBe("a, b, c and 2 more");
    expect(plural(1, "scan")).toBe("1 scan");
    expect(plural(2, "branch", "branches")).toBe("2 branches");
    const live = { ...(mockScans.find((s) => s.number === 14) as ScanSummary), live: true };
    expect(scanOption(live)).toMatch(/^Scan #14, main.*\(live\)$/);
  });
});

describe("branch names", () => {
  it("accepts what git would and refuses the rest with a reason", () => {
    for (const ok of ["cdk", "try/ansible", "v1.2", "a_b-c"])
      expect(nameProblem(ok), ok).toBeNull();
    for (const bad of ["", "-x", "a..b", "a b", "x/", "x.", "a".repeat(101)])
      expect(nameProblem(bad), bad).not.toBeNull();
    expect(nameProblem("21")).toMatch(/scan's number/);
    expect(nameProblem("cdk", ["cdk"])).toMatch(/taken/);
  });
});

describe("the rail beside the scans", () => {
  it("draws one straight line for one branch", () => {
    const rail = railOf([scan(3, [2]), scan(2, [1]), scan(1, [])]);
    expect(rail.lanes).toBe(1);
    expect(rail.rows.map((r) => [r.up, r.down])).toEqual([
      [false, true],
      [true, true],
      [true, false],
    ]);
  });

  it("gives a branch its own lane, bends it into its start and out of its merge", () => {
    const rows = [scan(4, [2, 3]), scan(3, [1], "b"), scan(2, [1]), scan(1, [])];
    const rail = railOf(rows);
    expect(rail.lanes).toBe(2);
    expect(rail.rows[0]).toMatchObject({ kind: "merge", lane: 0, merges: [1] });
    expect(rail.rows[1]).toMatchObject({ lane: 1, up: true, through: [0] });
    expect(rail.rows[2]?.through).toEqual([1]);
    expect(rail.rows[3]?.forks).toEqual([1]);
  });

  it("uses a lane again once the branch in it has ended", () => {
    const rows = [
      scan(6, [5], "late"),
      scan(5, [4]),
      scan(4, [2, 3]),
      scan(3, [2], "early"),
      scan(2, [1]),
      scan(1, []),
    ];
    const rail = railOf(rows);
    expect(rail.lanes).toBe(2);
    expect(rail.rows[0]?.lane).toBe(1);
    expect(rail.rows[3]?.lane).toBe(1);
  });

  it("hangs a price change on the main line and goes on below the page", () => {
    const rail = railOf([event("e"), scan(9, [8])]);
    expect(rail.rows[0]).toMatchObject({ kind: "event", lane: 0, down: true, up: false });
    expect(rail.rows[1]).toMatchObject({ up: true, down: true });
  });

  it("stays quick with 500 scans", () => {
    const rows = Array.from({ length: 500 }, (_, i) =>
      scan(500 - i, i === 499 ? [] : [499 - i], i % 7 ? "main" : `b${String(i % 49)}`),
    );
    const start = performance.now();
    railOf(rows);
    expect(performance.now() - start).toBeLessThan(500);
  });
});

describe("the chart over the scans", () => {
  const points = (values: (number | null)[], branch = "main"): ChartPoint[] =>
    values.map((value, i) => ({
      ref: `s${String(i + 1)}`,
      number: i + 1,
      kind: "scan",
      at: "",
      branch,
      value,
      title: null,
    }));
  const size = { width: 1100, height: 220 };

  it("leaves out scans without a price instead of drawing them at zero", () => {
    const d = drawChart(points([100, null, 300]), [], size, "price", null);
    expect(d.points.map((p) => p.number)).toEqual([1, 3]);
  });

  it("prints numbers that don't cover each other", () => {
    const d = drawChart(points([412, 1040, 862, 897, 900, 902, 899]), [], size, "price", null);
    const boxes = d.points.flatMap((p) => (p.label ? [p.label] : []));
    expect(boxes.length).toBeGreaterThan(3);
    for (const [i, a] of boxes.entries())
      for (const b of boxes.slice(i + 1))
        expect(Math.abs(a.x - b.x) > 20 || Math.abs(a.y - b.y) > 9).toBe(true);
  });

  it("drops most numbers when 500 scans stand close together", () => {
    const d = drawChart(
      points(Array.from({ length: 500 }, (_, i) => 500 + (i % 90))),
      [],
      size,
      "price",
      null,
    );
    expect(d.dense).toBe(true);
    expect(d.points.filter((p) => p.label).length).toBeLessThan(30);
    expect(d.axis.length).toBeLessThan(60);
    // "#497" is about 30 wide, and the next one starts after it.
    d.axis.slice(1).forEach((a, i) => {
      expect(a.x - (d.axis[i]?.x ?? 0)).toBeGreaterThan(36);
    });
  });

  it("draws the users that are asked for on the load chart", () => {
    const d = drawChart(points([480, 1410]), [], size, "load", 1000);
    expect(d.need?.y).toBeGreaterThan(0);
    expect(d.ticks[0]?.value).toBe(0);
  });

  it("copes with one scan and with no scan", () => {
    expect(drawChart(points([897]), [], size, "price", null).points).toHaveLength(1);
    expect(drawChart([], [], size, "price", null).points).toHaveLength(0);
    expect(niceTicks(0, 1000)).toEqual([0, 500, 1000]);
  });
});

describe("the steps from one price to the other", () => {
  const numbers = mockScans.filter((s) => s.status === "done").map((s) => s.number);

  it("adds up for every pair of scans of the sample", () => {
    for (const a of numbers)
      for (const b of numbers) {
        const c = changeBetween(a, b);
        const steps = sum(c.steps.map((s) => s.usd));
        expect(steps, `${String(a)} to ${String(b)}`).toBeCloseTo(totalOf(b) - totalOf(a), 2);
      }
  });

  it("starts each row where the row before ended", () => {
    const c = changeBetween(14, 21);
    const rows = bridgeOf(c).groups.flatMap((g) => g.rows);
    expect(rows[0]?.from).toBe(c.before.total_usd);
    rows.slice(1).forEach((r, i) => {
      expect(r.from).toBeCloseTo(rows[i]?.to ?? Number.NaN, 6);
    });
    expect(rows.at(-1)?.to).toBeCloseTo(c.after.total_usd, 2);
  });

  it("puts many small steps in one row until the group is opened", () => {
    const c = changeBetween(14, 21);
    const many: Step[] = Array.from({ length: 30 }, (_, i) => ({
      ...(c.steps[0] as Step),
      id: `x${String(i)}`,
      kind: "change",
      usd: i + 1,
    }));
    const closed = bridgeOf({ ...c, steps: many }).groups[0];
    expect(closed?.rows).toHaveLength(SHOWN + 1);
    expect(closed?.rows.at(-1)?.rest).toHaveLength(30 - SHOWN);
    const open = bridgeOf({ ...c, steps: many }, new Set(["Edited in the code"])).groups[0];
    expect(open?.rows).toHaveLength(30);
    expect(open?.usd).toBe(closed?.usd);
  });

  it("names the largest rise and saving, and keeps a first price apart", () => {
    const h = highlights(changeBetween(14, 21));
    expect(h.rise?.label).toBe("db primary");
    expect(h.saving?.label).toBe("nat-b");
    expect(h.first?.labels).toEqual(["waf"]);
  });

  it("says what the load and the providers' prices did when no edit moved the price", () => {
    const c = changeBetween(14, 21);
    const step = (kind: Step["kind"], usd: number): Step => ({
      ...(c.steps[0] as Step),
      kind,
      usd,
    });
    const steps = [step("load", 1000), step("load", 709), step("price", 0.2), step("change", 5)];
    expect(outside({ ...c, steps })).toEqual([{ what: "What your users do", usd: 1709 }]);
  });
});

describe("two sides to compare", () => {
  const all = branches.map(branchView);

  it("reads a number, a branch, a tag and a short id", () => {
    expect(sideOf("14", mockScans, all)?.title).toBe("Scan #14");
    expect(sideOf("cdk", mockScans, all)?.title).toBe(`cdk, scan #${String(headOf("cdk"))}`);
    const s = mockScans.find((x) => x.number === 17) as ScanSummary;
    expect(sideOf(s.short_id, mockScans, all)?.scan.number).toBe(17);
    expect(sideOf("nothing-like-it", mockScans, all)).toBeNull();
  });

  it("compares a scan with the one before it when only one side is given", () => {
    const { from, to } = pickSides(null, "21", mockScans, all);
    expect([from?.scan.number, to?.scan.number]).toEqual([20, 21]);
  });

  it("offers nothing when there is one scan only", () => {
    const one = mockScans.filter((s) => s.number === 11);
    expect(pickSides(null, null, one, []).from).toBeNull();
  });
});

describe("load on both sides", () => {
  const limit = (address: string, used: number, dimension = "cpu"): Limit => ({
    address,
    label: address,
    dimension,
    title: "CPU",
    used,
    demand: null,
    capacity: null,
    unit: "",
  });
  const cap = (limits: Limit[]): Capacity => ({
    users: 1000,
    holds_users: null,
    first: limits[0] ?? null,
    limits,
    hours_over: null,
  });

  it("pairs limits, also when a side doesn't have one", () => {
    const pairs = limitPairs({
      before: cap([limit("db", 2)]),
      after: cap([limit("db", 0.6), limit("cache", 0.9)]),
    });
    expect(pairs.map((p) => [p.address, p.before?.used ?? null, p.after?.used ?? null])).toEqual([
      ["db", 2, 0.6],
      ["cache", null, 0.9],
    ]);
  });

  it("keeps servers that share the work one part when one of them comes or goes", () => {
    const group = (used: number, ...members: string[]): Limit => ({
      ...limit(members[0] ?? "", used),
      members,
    });
    const before = cap([group(0.46, "a", "b")]);
    const after = cap([group(0.31, "b", "c")]);
    const [pair, ...more] = limitPairs({ before, after });
    expect(more).toEqual([]);
    expect([pair?.before?.used, pair?.after?.used]).toEqual([0.46, 0.31]);
    const one = changeBetween(14, 21).scenes[0];
    if (!one?.fixes[0]) throw new Error("no fix");
    const fix = { ...one.fixes[0], before: before.limits, after: after.limits };
    expect(stairs({ ...one, before, after, fixes: [fix] })[0]?.worst?.used).toBe(0.31);
    expect(limitFor(after, "c")?.used).toBe(0.31);
    expect(limitFor(after, "a")).toBeNull();
  });

  it("walks from correction to correction and always knows the fullest part", () => {
    const scene = changeBetween(14, 21).scenes[0];
    if (!scene) throw new Error("no scene");
    const steps = stairs(scene);
    expect(steps.length).toBe(scene.fixes.length);
    expect(steps.at(-1)?.worst?.used).toBeCloseTo(
      Math.max(...scene.after.limits.map((l) => l.used)),
      1,
    );
  });

  it("matches all instances of a resource and says when it is over its limit", () => {
    expect(covers("aws_instance.api[*]", "aws_instance.api[2]")).toBe(true);
    expect(covers("aws_instance.api", "aws_instance.api_b")).toBe(false);
    // The server names a group of like parts without an index.
    expect(covers("infra:aws_instance.api", "infra:aws_instance.api[2]")).toBe(true);
    expect(covers("aws_instance.api[*]", "aws_instance.api_b[0]")).toBe(false);
    expect(covers("aws_instance.api", "aws_instance.api[0]#root_volume")).toBe(false);
    const day = Array.from({ length: 24 }, (_, h) => (h >= 18 && h < 22 ? 1 : 0.4));
    expect(hoursText(day, 1.5)).toBe("over its limit from 18:00 to 22:00");
    expect(hoursText(day, 0.9)).toBe("never over its limit");
    // Its busiest moment is over, though no hour as a whole is.
    expect(hoursText([0.1, 0.6], 1.13)).toBe("over its limit only at the busiest moment");
    expect(hoursText(day, 3)).toBe("over its limit all day");
  });
});

describe("one resource through the scans", () => {
  const v = (number: number, usd: number | null, over: Partial<ResourceVersion> = {}) =>
    ({
      id: `s${String(number)}`,
      kind: "scan",
      scan: `s${String(number)}`,
      number,
      branch: "main",
      author: { name: "CJ", kind: "user" },
      at: "",
      usd,
      status: "changed",
      title: "",
      attributes: [],
      ...over,
    }) satisfies ResourceVersion;
  const attr = (name: string, after: string) => ({
    name,
    before: null,
    after,
    file: null,
    line: null,
  });

  it("knows who set a value last", () => {
    const life = [
      v(1, 1, { attributes: [attr("class", "a"), attr("zone", "x")] }),
      v(2, 2, { attributes: [attr("class", "b")] }),
    ];
    expect(lastSet(life).map((s) => [s.name, s.value, s.by.number])).toEqual([
      ["class", "b", 2],
      ["zone", "x", 1],
    ]);
  });

  it("compares with the scan before, not with a price pull in between", () => {
    const life = [v(1, 7), v(0, 9, { kind: "prices", number: null }), v(2, 9, { status: "same" })];
    expect(scanBefore(life, 2)?.number).toBe(1);
    expect(scanBefore(life, 0)).toBeUndefined();
    expect(deltaOf(life, 1)).toBe(2);
    expect(deltaOf(life, 2)).toBe(0);
  });

  it("gives no difference when a price is missing, and the whole price when it goes", () => {
    expect(deltaOf([v(1, null), v(2, 5)], 1)).toBeNull();
    expect(deltaOf([v(1, 40), v(2, null, { status: "removed" })], 1)).toBe(-40);
    expect(deltaOf([v(1, 40), v(2, 55)], 1)).toBe(15);
    expect(deltaOf([v(1, 40)], 0)).toBeNull();
  });
});

describe("request flow", () => {
  it("gives sliders a sensible reach around the definition's number", () => {
    expect(rangeFor({ default: 2 })).toEqual({ min: 1, max: 8, step: 1 });
    expect(rangeFor({ default: 0 })).toEqual({ min: 0, max: 10, step: 1 });
    const r = rangeFor({ default: 1000 });
    expect(r.max).toBeGreaterThanOrEqual(4000);
    expect(r.min).toBeLessThan(1000);
    expect(rangeFor({ default: 0.8 }).max).toBeCloseTo(3.2, 5);
  });

  it("says what is over its limit, and more is over with a higher load", () => {
    const calm = pressure(sharePhoto({ scale: 1, inputs: {} }));
    const busy = pressure(sharePhoto({ scale: 5, inputs: {} }));
    expect(calm.closest).not.toBeNull();
    expect(busy.over.length).toBeGreaterThan(calm.over.length);
    expect(rateText(1234.4)).toBe("1,234");
    expect(rateText(0.256)).toBe("0.26");
  });
});

describe("line differences", () => {
  it("keeps what is the same out, or in when asked", () => {
    expect(lineDiff("a\nb\nc", "a\nx\nc")).toEqual([
      { op: "-", text: "b" },
      { op: "+", text: "x" },
    ]);
    expect(lineDiff("a\nb", "a\nb\nc", true).map((l) => l.op)).toEqual([" ", " ", "+"]);
    expect(lineDiff("same", "same")).toEqual([]);
  });
});

describe("deployments of a scan", () => {
  it("says what a scan added or moved, by framework and cloud", () => {
    const at = (n: number) =>
      ({
        ...(mockScans.find((s) => s.number === n) as ScanSummary),
        deployments: deploymentsOf(n),
      }) satisfies ScanSummary;
    expect(deploymentNotes(at(21), at(20))).toEqual(["+ feed: Kubernetes on GKE"]);
    expect(deploymentNotes(at(20), at(19))).toEqual([
      "+ photos: Bicep on Azure",
      "+ reports: CloudFormation on AWS",
    ]);
    expect(deploymentNotes(at(22), at(21))).toEqual(["base: CDK"]);
    expect(deploymentNotes(at(21), at(21))).toEqual([]);
  });
});
