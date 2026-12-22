import { describe, expect, it } from "vitest";
import { absoluteRects, toElkGraph } from "@/lib/diagram/elk";
import { layout } from "@/lib/diagram/layout";
import { toFlow } from "@/lib/diagram/toFlow";
import { graph } from "../../fixtures";

describe("ELK layout", () => {
  const flow = toFlow(graph, new Set());

  it("nests ELK children under their group and keeps edges on the root", () => {
    const elk = toElkGraph(flow.nodes, flow.edges);
    const aws = elk.children?.find((c) => c.id === "g:aws");
    expect(aws?.children?.some((c) => c.id === "g:aws/ap-south-1")).toBe(true);
    expect(elk.edges?.length).toBe(flow.edges.length);
    expect(elk.layoutOptions?.["elk.hierarchyHandling"]).toBe("INCLUDE_CHILDREN");
  });

  it("places every node inside its parent group", async () => {
    const { nodes: laid } = await layout(flow.nodes, flow.edges);
    const rects = absoluteRects(laid);
    for (const n of laid) {
      if (!n.parentId) continue;
      const r = rects.get(n.id);
      const p = rects.get(n.parentId);
      expect(r && p).toBeTruthy();
      if (!r || !p) continue;
      expect(r.x).toBeGreaterThanOrEqual(p.x);
      expect(r.y).toBeGreaterThanOrEqual(p.y);
      expect(r.x + r.width).toBeLessThanOrEqual(p.x + p.width + 0.5);
      expect(r.y + r.height).toBeLessThanOrEqual(p.y + p.height + 0.5);
    }
  });
});
