import { beforeAll, describe, expect, it } from "vitest";
import type { Evaluation, GraphView, Timeline } from "@/lib/api/types";
import { buildLoadFlow, flowAt } from "@/lib/diagram/loadflow";
import { toFlow } from "@/lib/diagram/toFlow";
import { nodeSize, RACK_ROW } from "@/lib/diagram/types";
import { exampleEvaluation, exampleGraph, scalingExample } from "@/lib/mocks/scaling";
import { hourlyAt, loadAt, partsOf, present, rackAt, toldOf } from "@/lib/scaling";

let evaluation: Evaluation;
let graph: GraphView;
let timeline: Timeline;

beforeAll(async () => {
  const shop = scalingExample("scan_scaling-shop");
  if (!shop) throw new Error("fixture");
  evaluation = await exampleEvaluation(shop, "scn_scaling-shop");
  graph = await exampleGraph(shop);
  if (!evaluation.timeline) throw new Error("fixture");
  timeline = evaluation.timeline;
});

describe("the shop that scales, as the engine answers it", () => {
  it("has a part of every kind, each on the map", () => {
    const parts = partsOf(evaluation.scaling, timeline);
    const units = [...parts.values()].flat().map((p) => p.scales?.unit);
    for (const unit of ["instances", "pods", "nodes", "tasks", "environments", "ACUs"])
      expect(units).toContain(unit);
    const drawn = new Set(graph.resources.map((r) => r.address));
    for (const address of parts.keys()) expect(drawn).toContain(address);
  });

  it("tells the pods before the nodes they need", () => {
    const told = toldOf(timeline);
    expect(told.map((t) => t.event.at_s)).toEqual(
      told.map((t) => t.event.at_s).sort((a, b) => a - b),
    );
    const node = told.findIndex((t) => t.event.reason === "room");
    const at = told[node]?.event.at_s;
    const pods = told.findIndex((t) => t.event.at_s === at && t.track.unit === "pods");
    if (pods >= 0) expect(pods).toBeLessThan(node);
  });

  it("counts every instance that is paid for in the cost of an hour", () => {
    const at = timeline.profile.peak_at_s;
    const all = timeline.scaling.reduce(
      (n, t) => n + present(rackAt(t, at, 0)) * Number(t.usd_per_hour ?? 0),
      0,
    );
    expect(hourlyAt(timeline, at)).toBeCloseTo(all, 9);
    expect(hourlyAt(timeline, at) ?? 0).toBeGreaterThan(hourlyAt(timeline, 4 * 3600) ?? 0);
  });

  it("carries the load of the moment on every hop, and keeps the map in place", () => {
    const scaling = new Set(partsOf(evaluation.scaling, timeline).keys());
    const rest = buildLoadFlow(graph, evaluation.load, scaling);
    const at = (s: number) =>
      flowAt(rest, buildLoadFlow(graph, loadAt(evaluation.load, timeline, s), scaling), 2.4);
    const night = at(5 * 3600);
    const peak = at(timeline.profile.peak_at_s);
    expect(peak.totalHandled).toBeGreaterThan(night.totalHandled * 2);
    expect(peak.nodes.map((n) => [n.id, n.x, n.y])).toEqual(
      rest.nodes.map((n) => [n.id, n.x, n.y]),
    );
    const widest = (m: typeof rest) => Math.max(...m.links.map((l) => l.width));
    expect(widest(peak)).toBeGreaterThan(widest(night));
  });

  it("has a higher box for a part with a rack", () => {
    const address = "aws_autoscaling_group.api";
    const size = (scaling?: ReadonlySet<string>) => {
      const node = toFlow(graph, new Set(), { scaling }).nodes.find((n) => n.id === address);
      if (!node) throw new Error("fixture");
      return nodeSize(node);
    };
    expect(size(new Set([address])).height).toBe(size().height + RACK_ROW);
  });
});
