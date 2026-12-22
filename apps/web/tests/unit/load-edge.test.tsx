import { render } from "@testing-library/react";
import { ReactFlowProvider, Position } from "@xyflow/react";
import { describe, expect, it } from "vitest";
import { DiagramContext, type DiagramContextValue } from "@/components/diagram/context";
import { LoadEdge } from "@/components/diagram/LoadEdge";

const ctx = (faded: boolean) =>
  ({
    styles: { nodes: {}, edges: { e1: { width: 3, faded } } },
    lenses: ["load"],
    routes: {},
    labelAt: {},
    labels: new Map(),
    costs: {},
    deltas: null,
    securityGroupLabels: {},
    toggleGroup: () => undefined,
    expandChip: () => undefined,
    collapsed: new Set(),
  }) as unknown as DiagramContextValue;

function renderEdge(faded: boolean) {
  const props = {
    id: "e1",
    source: "a",
    target: "b",
    sourceX: 0,
    sourceY: 0,
    targetX: 400,
    targetY: 300,
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
    data: { graphEdgeIds: ["e1"] },
  } as unknown as Parameters<typeof LoadEdge>[0];
  return render(
    <ReactFlowProvider>
      <DiagramContext.Provider value={ctx(faded)}>
        <svg>
          <LoadEdge {...props} />
        </svg>
      </DiagramContext.Provider>
    </ReactFlowProvider>,
  );
}

describe("LoadEdge", () => {
  // Opacity (and a transition on it) is composited on the GPU, which made Chrome leave stale
  // copies of edges behind while the diagram panned. Edges fade with stroke-opacity instead.
  it("fades with stroke-opacity, never opacity", () => {
    for (const faded of [false, true]) {
      const { container, unmount } = renderEdge(faded);
      const path = container.querySelector("path.react-flow__edge-path");
      expect(path).not.toBeNull();
      const style = (path as SVGPathElement).style;
      expect(style.opacity).toBe("");
      expect(style.strokeOpacity).toBe(faded ? "0.22" : "0.85");
      expect(style.transition).not.toMatch(/(^|[\s,])opacity/);
      unmount();
    }
  });
});
