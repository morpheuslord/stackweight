import { describe, expect, it } from "vitest";
import { edgeLabels, initialViewport, READABLE_ZOOM } from "@/components/diagram/Diagram";
import { arrowHead, labelSize, placeLabels, roundedPath } from "@/lib/diagram/labels";
import type { FlowEdge } from "@/lib/diagram/types";
import type { LensStyles } from "@/lib/lenses/types";

describe("placeLabels", () => {
  it("puts a label on its route, clear of the resources", () => {
    const routes = {
      e: [
        { x: 0, y: 0 },
        { x: 0, y: 200 },
      ],
    };
    const node = { x: -40, y: 80, width: 80, height: 40 };
    const at = placeLabels([{ edgeId: "e", text: "2,000 req/s" }], routes, [node]).e;
    expect(at).toBeDefined();
    if (!at) return;
    expect(at.x).toBe(0);
    const { height } = labelSize("2,000 req/s");
    const clear = at.y + height / 2 <= node.y || at.y - height / 2 >= node.y + node.height;
    expect(clear).toBe(true);
  });

  it("leaves a label off when its route has no free spot", () => {
    const routes = {
      e: [
        { x: 0, y: 0 },
        { x: 10, y: 0 },
      ],
    };
    const wall = { x: -100, y: -100, width: 300, height: 300 };
    expect(placeLabels([{ edgeId: "e", text: "x" }], routes, [wall]).e).toBeUndefined();
  });

  it("keeps two labels apart", () => {
    const route = [
      { x: 0, y: 0 },
      { x: 400, y: 0 },
    ];
    const out = placeLabels(
      [
        { edgeId: "a", text: "500 get/s" },
        { edgeId: "b", text: "500 put/s" },
      ],
      { a: route, b: route },
      [],
    );
    expect(out.a && out.b && Math.abs(out.a.x - out.b.x)).toBeGreaterThan(50);
  });
});

describe("route drawing", () => {
  it("rounds the corners of an orthogonal route", () => {
    const d = roundedPath(
      [
        { x: 0, y: 0 },
        { x: 0, y: 50 },
        { x: 50, y: 50 },
      ],
      6,
    );
    expect(d).toMatch(/^M0\.0,0\.0 L0\.0,44\.0 Q0\.0,50\.0 6\.0,50\.0 L50\.0,50\.0$/);
  });
  it("points the arrowhead along the last segment", () => {
    const d = arrowHead([
      { x: 0, y: 0 },
      { x: 0, y: 100 },
    ]);
    expect(d).toContain("L0.0,100.0");
  });
});

describe("edgeLabels", () => {
  const e = (source: string, target: string): FlowEdge => ({
    id: `${source}->${target}`,
    source,
    target,
    data: { graphEdgeIds: [`${source}->${target}`], crossesZone: false, kind: "data_flow" },
  });
  it("prints one label for a run of equal labels from one source", () => {
    const edges = [e("alb", "a1"), e("alb", "a2"), e("alb", "a3"), e("users", "alb")];
    const styles: LensStyles = {
      nodes: {},
      edges: {
        "alb->a1": { label: "667 req/s", width: 2 },
        "alb->a2": { label: "667 req/s", width: 2 },
        "alb->a3": { label: "667 req/s", width: 2 },
        "users->alb": { label: "2,000 req/s", width: 2.6 },
      },
    };
    const out = edgeLabels(edges, styles);
    expect([...out.values()].sort()).toEqual(["2,000 req/s", "667 req/s each"]);
  });
  it("leaves faded edges unlabelled", () => {
    const out = edgeLabels([e("a", "b")], {
      nodes: {},
      edges: { "a->b": { label: "1/s", faded: true } },
    });
    expect(out.size).toBe(0);
  });
});

describe("initialViewport", () => {
  it("fits a small stack whole, never above 100%", () => {
    const vp = initialViewport(
      { x: 0, y: 0, width: 400, height: 300 },
      { width: 1000, height: 800 },
    );
    expect(vp.zoom).toBe(1);
  });
  it("opens a large stack at a readable zoom, at its top left", () => {
    const vp = initialViewport(
      { x: 0, y: 0, width: 4000, height: 3000 },
      { width: 1000, height: 800 },
    );
    expect(vp.zoom).toBe(READABLE_ZOOM);
    expect(vp.x).toBeGreaterThan(0);
    expect(vp.y).toBeGreaterThan(0);
  });
});
