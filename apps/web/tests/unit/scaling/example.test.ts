import { beforeAll, describe, expect, it } from "vitest";
import type { Evaluation, GraphView, Timeline } from "@/lib/api/types";
import { buildLoadFlow, flowAt } from "@/lib/diagram/loadflow";
import { toFlow } from "@/lib/diagram/toFlow";
import { nodeSize, RACK_ROW } from "@/lib/diagram/types";
import { exampleEvaluation, exampleGraph, scalingExample } from "@/lib/mocks/scaling";
import { hourlyAt, loadAt, partsOf, peakWords, present, rackAt, toldOf } from "@/lib/scaling";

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

describe("the less usual kinds", () => {
  it("are on the map and in the day, whatever they count in", async () => {
    const kinds = scalingExample("scan_scaling-kinds");
    if (!kinds) throw new Error("fixture");
    const found = await exampleEvaluation(kinds, "scn_scaling-kinds");
    const drawn = new Set((await exampleGraph(kinds)).resources.map((r) => r.address));
    const parts = partsOf(found.scaling, found.timeline, found.load);
    const both = [...parts.values()].flat();
    for (const address of parts.keys()) expect(drawn).toContain(address);
    for (const unit of ["Jobs", "prepared environments", "RU/s", "throughput units", "nodes"])
      expect(both.some((p) => p.scales?.unit === unit && p.track)).toBe(true);
    // The plan and the app on it have the same instances.
    const [app] = parts.get("azurerm_linux_web_app.site") ?? [];
    const [plan] = parts.get("azurerm_service_plan.site") ?? [];
    expect(plan?.track).toBe(app?.track);
  });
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

  it("shows no group in red whose scaling carries the peak", () => {
    const api = evaluation.load.resources["aws_autoscaling_group.api"];
    expect(api?.peak_utilisation).toBeLessThan(0.6);
    const parts = partsOf(evaluation.scaling, null, evaluation.load);
    expect(peakWords(parts.get("aws_autoscaling_group.api"))).toBe(
      "with the 8 instances it scales to, 210% with the 2 it starts with",
    );
    expect(peakWords(parts.get("aws_dynamodb_table.sessions"))).toContain("read units");
    // A moment of the day has its own count, so nothing is added to it.
    const now = loadAt(evaluation.load, timeline, timeline.profile.peak_at_s);
    expect(
      peakWords(partsOf(evaluation.scaling, timeline, now).get("aws_autoscaling_group.api")),
    ).toBe("");
  });

  it("gives a folded frame room for the rack of what is inside", () => {
    const scaling = new Set(partsOf(evaluation.scaling, timeline).keys());
    const all = toFlow(graph, new Set(["g:aws"]), { scaling });
    const chip = all.nodes.find((n) => n.type === "chip" && n.data.rack);
    expect(chip && nodeSize(chip).height).toBe(28 + RACK_ROW + 4);
    // Free parts are folded away, but not those that scale: their machines cost something.
    const free = { ...graph, resources: graph.resources.map((r) => ({ ...r, free: true })) };
    const drawn = toFlow(free, new Set(), { scaling }).nodes.map((n) => n.id);
    for (const address of scaling) expect(drawn).toContain(address);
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
