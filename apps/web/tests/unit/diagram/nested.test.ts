import { describe, expect, it } from "vitest";
import { absoluteRects } from "@/lib/diagram/elk";
import type { Rect } from "@/lib/diagram/hull";
import { nestedLayout, ranks, routeEdges, simplify } from "@/lib/diagram/nested";
import { toFlow } from "@/lib/diagram/toFlow";
import type { FlowEdge, FlowNode, Point } from "@/lib/diagram/types";
import { graph } from "../../fixtures";

const G_VPC = "g:aws/ap-south-1/vpc-0a1f";
const G_AZ_A = `${G_VPC}/ap-south-1a`;
const G_AZ_B = `${G_VPC}/ap-south-1b`;

const overlap = (a: Rect, b: Rect) =>
  a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;

describe("nested layout (Network view)", () => {
  const flow = toFlow(graph, new Set());
  const { nodes, routes } = nestedLayout(flow.nodes, flow.edges);
  const rects = absoluteRects(nodes);
  const leaves = nodes.filter((n) => n.type !== "group");

  it("ranks resources by their distance from an entry point", () => {
    const r = ranks(flow.nodes, flow.edges);
    expect(r.get("ext:users")).toBe(0);
    expect(r.get("aws_lb.public")).toBe(1);
    expect(r.get("aws_instance.api[0]")).toBe(2);
    expect(r.get("aws_db_instance.main")).toBe(3);
    expect(r.get("aws_db_instance.main#standby")).toBe(4);
    // A reference (the CDN naming its firewall) puts the target beside its source.
    expect(r.get("aws_wafv2_web_acl.edge")).toBe(r.get("aws_cloudfront_distribution.media"));
    // Alarms are on no edge: no rank.
    expect(r.has("aws_cloudwatch_metric_alarm.db_cpu")).toBe(false);
  });

  it("keeps every node inside its frame and frames inside theirs", () => {
    for (const n of nodes) {
      if (!n.parentId) continue;
      const c = rects.get(n.id);
      const p = rects.get(n.parentId);
      if (!c || !p) throw new Error(`missing rect for ${n.id}`);
      expect(c.x).toBeGreaterThanOrEqual(p.x);
      expect(c.y).toBeGreaterThanOrEqual(p.y);
      expect(c.x + c.width).toBeLessThanOrEqual(p.x + p.width + 0.5);
      expect(c.y + c.height).toBeLessThanOrEqual(p.y + p.height + 0.5);
    }
  });

  it("never overlaps two resources", () => {
    for (let i = 0; i < leaves.length; i++)
      for (let j = i + 1; j < leaves.length; j++) {
        const a = rects.get(leaves[i]?.id ?? "");
        const b = rects.get(leaves[j]?.id ?? "");
        if (a && b) expect(overlap(a, b), `${leaves[i]?.id} / ${leaves[j]?.id}`).toBe(false);
      }
  });

  it("stays compact: the whole stack fits a laptop canvas at a readable zoom", () => {
    const xs = [...rects.values()];
    const w = Math.max(...xs.map((r) => r.x + r.width)) - Math.min(...xs.map((r) => r.x));
    const h = Math.max(...xs.map((r) => r.y + r.height)) - Math.min(...xs.map((r) => r.y));
    // The canvas is about 930 by 760 at 1600 by 1000; at 80% zoom that holds 1160 by 950.
    expect(w).toBeLessThan(1160);
    expect(h).toBeLessThan(950);
  });

  it("puts zones side by side, request flow down, public subnets above private", () => {
    const a = rects.get(G_AZ_A);
    const b = rects.get(G_AZ_B);
    expect(a && b && Math.abs(a.y - b.y) < 1).toBe(true);
    const alb = rects.get("aws_lb.public");
    const api = rects.get("aws_instance.api[0]");
    const db = rects.get("aws_db_instance.main");
    if (!alb || !api || !db) throw new Error("missing");
    expect(alb.y).toBeLessThan(api.y);
    expect(api.y).toBeLessThan(db.y);
    const pub = rects.get(`${G_AZ_A}/subnet-pub-a`);
    const prv = rects.get(`${G_AZ_A}/subnet-prv-a`);
    expect(pub && prv && pub.y < prv.y).toBe(true);
  });

  it("routes every edge orthogonally from its source to its target", () => {
    for (const e of flow.edges) {
      const pts = routes[e.id];
      expect(pts, e.id).toBeDefined();
      if (!pts) continue;
      for (let i = 0; i < pts.length - 1; i++) {
        const p = pts[i] as Point;
        const q = pts[i + 1] as Point;
        expect(Math.abs(p.x - q.x) < 0.5 || Math.abs(p.y - q.y) < 0.5).toBe(true);
      }
    }
  });

  it("keeps routes off the resources they do not connect", () => {
    let hits = 0;
    for (const e of flow.edges) {
      const pts = routes[e.id] ?? [];
      for (let i = 0; i < pts.length - 1; i++) {
        const p = pts[i] as Point;
        const q = pts[i + 1] as Point;
        for (const n of leaves) {
          if (n.id === e.source || n.id === e.target) continue;
          const r = rects.get(n.id);
          if (!r) continue;
          const seg = {
            x: Math.min(p.x, q.x),
            y: Math.min(p.y, q.y),
            width: Math.abs(p.x - q.x),
            height: Math.abs(p.y - q.y),
          };
          if (overlap(seg, r)) hits += 1;
        }
      }
    }
    expect(hits).toBe(0);
  });
});

describe("routeEdges", () => {
  const box = (x: number, y: number): Rect => ({ x, y, width: 100, height: 50 });
  const edge = (source: string, target: string): FlowEdge => ({
    id: `${source}->${target}`,
    source,
    target,
    data: { graphEdgeIds: [], crossesZone: false, kind: "data_flow" },
  });

  it("goes around a resource in the way", () => {
    const rects = new Map([
      ["a", box(0, 0)],
      ["blocker", box(0, 100)],
      ["b", box(0, 200)],
    ]);
    const routes = routeEdges([edge("a", "b")], rects);
    const pts = routes["a->b"] ?? [];
    const blocker = rects.get("blocker") as Rect;
    for (let i = 0; i < pts.length - 1; i++) {
      const p = pts[i] as Point;
      const q = pts[i + 1] as Point;
      const crosses =
        Math.max(p.x, q.x) > blocker.x &&
        Math.min(p.x, q.x) < blocker.x + blocker.width &&
        Math.max(p.y, q.y) > blocker.y &&
        Math.min(p.y, q.y) < blocker.y + blocker.height;
      expect(crosses).toBe(false);
    }
  });

  it("leaves one source through one point, so its edges bundle", () => {
    const rects = new Map([
      ["s", box(150, 0)],
      ["l", box(0, 200)],
      ["r", box(300, 200)],
    ]);
    const routes = routeEdges([edge("s", "l"), edge("s", "r")], rects);
    expect(routes["s->l"]?.[0]).toEqual(routes["s->r"]?.[0]);
  });

  it("simplify drops repeated and collinear points", () => {
    expect(
      simplify([
        { x: 0, y: 0 },
        { x: 0, y: 0 },
        { x: 0, y: 10 },
        { x: 0, y: 20 },
        { x: 10, y: 20 },
      ]),
    ).toEqual([
      { x: 0, y: 0 },
      { x: 0, y: 20 },
      { x: 10, y: 20 },
    ]);
  });
});

describe("toFlow view modes", () => {
  it("Flow view has no frames and one chip for all the free resources", () => {
    const { nodes } = toFlow(graph, new Set(), { containment: false });
    expect(nodes.some((n: FlowNode) => n.type === "group")).toBe(false);
    expect(nodes.every((n) => !n.parentId)).toBe(true);
    const chips = nodes.filter((n) => n.type === "chip");
    expect(chips).toHaveLength(1);
    expect(chips[0]?.id).toBe("free:*");
  });

  it("sizes data stores large and alarms compact", () => {
    const { nodes } = toFlow(graph, new Set());
    const size = (id: string) => {
      const n = nodes.find((x) => x.id === id);
      return n?.type === "resource" || n?.type === "derived" ? n.data.size : undefined;
    };
    expect(size("aws_db_instance.main")).toBe("large");
    expect(size("aws_cloudwatch_metric_alarm.db_cpu")).toBe("compact");
    expect(size("aws_instance.api[0]")).toBe("standard");
  });
});
