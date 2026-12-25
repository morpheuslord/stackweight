import { describe, expect, it } from "vitest";
import { bandOf, BAND_PATTERN, resourceBands } from "@/lib/lenses/bands";
import { bottlenecksLens } from "@/lib/lenses/bottlenecks";
import { combine } from "@/lib/lenses/combine";
import { costLens } from "@/lib/lenses/cost";
import { divisionLens } from "@/lib/lenses/division";
import { loadLens } from "@/lib/lenses/load";
import type { LensStyles } from "@/lib/lenses/types";
import { evaluation, graph } from "../../fixtures";

const DB = "aws_db_instance.main";
const S3 = "aws_s3_bucket.media";
const API0 = "aws_instance.api[0]";

describe("bands", () => {
  it("band boundaries 0.6 and 0.9 are mid", () => {
    expect(bandOf(0.5999)).toBe("low");
    expect(bandOf(0.6)).toBe("mid");
    expect(bandOf(0.75)).toBe("mid");
    expect(bandOf(0.9)).toBe("mid");
    expect(bandOf(0.9001)).toBe("high");
    expect(bandOf(2.08)).toBe("high");
  });
  it("gives a resource without a capacity figure no band, and one at a limit of zero the top one", () => {
    const { resources, bottlenecks } = evaluation.load;
    const db = resources[DB];
    const first = bottlenecks[0];
    if (!db || !first) throw new Error("the fixture has a database and a bottleneck");
    const bands = resourceBands({
      resources: {
        [DB]: { ...db, peak_utilisation: 0.2 },
        [S3]: { ...db, address: S3, peak_utilisation: null },
        [API0]: { ...db, address: API0, peak_utilisation: null },
      },
      bottlenecks: [{ ...first, address: API0, utilisation: null }],
    });
    expect(bands).toEqual({ [DB]: "low", [API0]: "high" });
  });
  it("every band has a pattern so colour is not the only signal", () => {
    expect(new Set(Object.values(BAND_PATTERN)).size).toBe(3);
  });
});

describe("load lens", () => {
  const styles = loadLens(evaluation, graph);
  it("load edge width grows with ops/s", () => {
    const users = styles.edges["ext:users->aws_lb.public"]?.width ?? 0;
    const perApi = styles.edges[`aws_lb.public->${API0}`]?.width ?? 0;
    const miss = styles.edges[`aws_cloudfront_distribution.media->${S3}`]?.width ?? 0;
    expect(users).toBeGreaterThan(perApi);
    expect(perApi).toBeGreaterThan(miss);
  });
  it("bars carry utilisation, band and a percentage label", () => {
    expect(styles.nodes[DB]?.bar).toMatchObject({ band: "high", label: "208%" });
    expect(styles.nodes[API0]?.bar?.band).toBe("mid");
    expect(styles.nodes[S3]?.bar?.band).toBe("low");
  });
  it("shows a share of traffic where a resource has no capacity figure", () => {
    const lb = styles.nodes["aws_lb.public"]?.bar;
    expect(lb).toMatchObject({ share: true, label: "15% · 1,500/s" });
    expect(lb?.band).toBeUndefined();
    expect(lb?.title).toMatch(/of the stack's traffic, 1,500 per second/);
  });
  it("says quietly when no traffic reaches a resource, and leaves free ones alone", () => {
    const managed = graph.resources.find(
      (r) => !r.free && !evaluation.load.resources[r.address] && !styles.nodes[r.address]?.bar,
    );
    expect(managed && styles.nodes[managed.address]?.note).toBe("no traffic");
    const free = graph.resources.find((r) => r.free);
    expect(free && styles.nodes[free.address]).toBeUndefined();
    const combined = combine(["load", "cost"], { load: styles, cost: costLens(evaluation, graph) });
    expect(managed && combined.nodes[managed.address]?.note).toBe("no traffic");
  });
});

describe("cost lens", () => {
  const styles = costLens(evaluation, graph);
  it("cost dashes billable transfer edges with their monthly cost", () => {
    const e = styles.edges["aws_db_instance.main->aws_db_instance.main#standby"];
    expect(e?.dashed).toBe(true);
    expect(e?.label).toBe("$6/mo");
    expect(styles.edges["aws_nat_gateway.main->ext:fcm"]?.dashed).toBe(true);
    expect(styles.edges["aws_lb.public->aws_instance.api[0]"]).toBeUndefined();
  });
  it("gives each priced node its monthly figure and share", () => {
    expect(styles.nodes[DB]?.cost).toMatchObject({ monthly: 127, state: "partial" });
    const shares = Object.values(styles.nodes).map((n) => n.cost?.share ?? 0);
    expect(Math.max(...shares)).toBeCloseTo(1, 5);
  });
  it("marks nodes that are not fully priced", () => {
    const states = Object.values(styles.nodes).map((n) => n.cost?.state);
    expect(states).toContain("unknown");
    expect(states.filter((s) => s === "partial" || s === "unknown").length).toBeGreaterThan(0);
  });
  it("bars are the share of the largest cost", () => {
    const values = Object.values(styles.nodes).map((n) => n.bar?.value ?? 0);
    expect(Math.max(...values)).toBeCloseTo(1, 5);
    expect(styles.nodes[DB]?.label).toBe("$127");
  });
});

describe("bottlenecks lens", () => {
  const styles = bottlenecksLens(evaluation, graph);
  it("bottleneck outlines utilisation > 0.9 and fades < 0.6", () => {
    expect(styles.nodes[DB]).toMatchObject({ outline: true, rank: 1 });
    expect(styles.nodes[API0]?.outline).toBeFalsy();
    expect(styles.nodes[API0]?.faded).toBeFalsy();
    expect(styles.nodes["aws_nat_gateway.main"]?.faded).toBe(true);
  });
  it("highlights the paths that feed a bottleneck", () => {
    expect(styles.edges[`${API0}->${DB}`]?.highlighted).toBe(true);
    expect(styles.edges[`aws_lb.public->${API0}`]?.highlighted).toBe(true);
    expect(styles.edges["aws_nat_gateway.main->ext:fcm"]?.faded).toBe(true);
  });
});

describe("division lens", () => {
  const styles = divisionLens(evaluation, graph);
  it("division colours edges by action", () => {
    const write = styles.edges[`${API0}->${DB}`];
    const views = styles.edges["ext:users->aws_cloudfront_distribution.media"];
    expect(write?.color).toBeDefined();
    expect(write?.color).not.toBe(views?.color);
    expect(write?.label).toBe("send_message");
  });
  it("splits node bars by driver share", () => {
    const segs = styles.nodes[DB]?.bar?.segments ?? [];
    expect(segs.length).toBe(2);
    expect(segs.reduce((s, x) => s + x.share, 0)).toBeCloseTo(1, 5);
  });
});

describe("combine", () => {
  const load: LensStyles = {
    nodes: { a: { bar: { value: 0.7, band: "mid", label: "70%" } } },
    edges: { e: { width: 4, label: "500/s" } },
  };
  const cost: LensStyles = {
    nodes: { a: { bar: { value: 1, label: "$10" }, label: "$10" } },
    edges: { e: { color: "c-cost", dashed: true, label: "$1/mo" } },
  };
  const bottle: LensStyles = {
    nodes: { a: { outline: true, rank: 1 } },
    edges: { e: { color: "c-bottle", highlighted: true } },
  };
  const division: LensStyles = {
    nodes: { a: { bar: { value: 1, label: "split", segments: [] } } },
    edges: { e: { width: 2, color: "c-div" } },
  };
  const all = { load, cost, bottlenecks: bottle, division };

  it("takes edge width from Load, else Division", () => {
    expect(combine(["load", "division"], all).edges.e?.width).toBe(4);
    expect(combine(["division"], all).edges.e?.width).toBe(2);
  });
  it("takes edge colour from Division, then Bottlenecks, then Cost", () => {
    expect(combine(["cost", "bottlenecks", "division"], all).edges.e?.color).toBe("c-div");
    expect(combine(["cost", "bottlenecks"], all).edges.e?.color).toBe("c-bottle");
    expect(combine(["cost"], all).edges.e?.color).toBe("c-cost");
  });
  it("takes the node bar from the first of Load, Cost, Division that is active", () => {
    expect(combine(["division", "cost"], all).nodes.a?.bar?.label).toBe("$10");
    expect(combine(["division", "load"], all).nodes.a?.bar?.label).toBe("70%");
  });
  it("takes outline and fading only from Bottlenecks", () => {
    expect(combine(["load"], all).nodes.a?.outline).toBeFalsy();
    expect(combine(["load", "bottlenecks"], all).nodes.a).toMatchObject({
      outline: true,
      rank: 1,
      bar: { label: "70%" },
    });
  });
  it("keeps the cost label and dash when Cost is combined with Load", () => {
    const c = combine(["load", "cost"], all);
    expect(c.nodes.a?.label).toBe("$10");
    expect(c.edges.e?.dashed).toBe(true);
  });
});
