import type { ElkExtendedEdge, ElkNode } from "elkjs/lib/elk-api";
import type { Rect } from "./hull";
import {
  nodeSize,
  type EdgeRoutes,
  type FlowEdge,
  type FlowNode,
  type GroupKind,
  type Point,
  type ViewMode,
} from "./types";

/**
 * Room inside each frame. The frame label sits on the top rule (subnets: inside, top left),
 * so the top padding clears it; sides stay tight so the nesting reads as hairlines.
 */
const GROUP_PADDING: Record<GroupKind, string> = {
  provider: "[top=26,left=14,bottom=14,right=14]",
  region: "[top=26,left=14,bottom=14,right=14]",
  network: "[top=26,left=14,bottom=14,right=14]",
  zone: "[top=24,left=12,bottom=12,right=12]",
  subnet: "[top=28,left=10,bottom=10,right=10]",
};

const SHARED: Record<string, string> = {
  "elk.algorithm": "layered",
  "elk.edgeRouting": "ORTHOGONAL",
  // Edges from one node to several leave through one point and share their first run.
  "elk.layered.mergeEdges": "true",
  "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
  "elk.layered.thoroughness": "40",
  "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
  "elk.layered.nodePlacement.bk.fixedAlignment": "BALANCED",
  "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
  "elk.layered.spacing.edgeNodeBetweenLayers": "14",
  "elk.layered.spacing.edgeEdgeBetweenLayers": "8",
  "elk.spacing.edgeNode": "14",
  "elk.spacing.edgeEdge": "8",
  "elk.spacing.componentComponent": "28",
  "elk.separateConnectedComponents": "false",
  // Edge points relative to the root, so they draw straight onto the flow canvas.
  "elk.json.edgeCoords": "ROOT",
};

/** Network: frames nest, request flow runs down. Flow: no frames, layers run left to right. */
export const ROOT_OPTIONS: Record<Exclude<ViewMode, "flat">, Record<string, string>> = {
  network: {
    ...SHARED,
    "elk.direction": "DOWN",
    "elk.hierarchyHandling": "INCLUDE_CHILDREN",
    "elk.layered.spacing.nodeNodeBetweenLayers": "40",
    "elk.spacing.nodeNode": "18",
    "elk.padding": "[top=12,left=12,bottom=12,right=12]",
  },
  flow: {
    ...SHARED,
    "elk.direction": "RIGHT",
    "elk.layered.spacing.nodeNodeBetweenLayers": "56",
    "elk.spacing.nodeNode": "16",
    "elk.padding": "[top=12,left=12,bottom=12,right=12]",
  },
};

/** Builds the nested ELK graph: children under their group, every edge on the root. */
export function toElkGraph(
  nodes: FlowNode[],
  edges: FlowEdge[],
  mode: Exclude<ViewMode, "flat"> = "network",
): ElkNode {
  const root: ElkNode = { id: "root", layoutOptions: ROOT_OPTIONS[mode], children: [], edges: [] };
  const byId = new Map<string, ElkNode>();
  for (const n of nodes) {
    const elk: ElkNode =
      n.type === "group" ? { id: n.id, width: 0, height: 0 } : { id: n.id, ...nodeSize(n) };
    if (n.type === "group") {
      elk.children = [];
      elk.layoutOptions = { "elk.padding": GROUP_PADDING[n.data.kind] };
    }
    byId.set(n.id, elk);
  }
  for (const n of nodes) {
    const elk = byId.get(n.id);
    if (!elk) continue;
    const parent = n.parentId ? byId.get(n.parentId) : root;
    (parent ?? root).children?.push(elk);
  }
  root.edges = edges
    .filter((e) => byId.has(e.source) && byId.has(e.target))
    .map((e): ElkExtendedEdge => ({ id: e.id, sources: [e.source], targets: [e.target] }));
  return root;
}

/** Copies ELK positions (relative to the parent, like React Flow) and group sizes onto the nodes. */
export function applyLayout(nodes: FlowNode[], laid: ElkNode): FlowNode[] {
  const placed = new Map<string, ElkNode>();
  const walk = (n: ElkNode) => {
    placed.set(n.id, n);
    n.children?.forEach(walk);
  };
  walk(laid);
  return nodes.map((n) => {
    const p = placed.get(n.id);
    if (!p) return n;
    const position = { x: p.x ?? 0, y: p.y ?? 0 };
    if (n.type === "group") {
      return {
        ...n,
        position,
        width: p.width ?? 0,
        height: p.height ?? 0,
        style: { width: p.width, height: p.height },
      };
    }
    return { ...n, position };
  });
}

/** The orthogonal route ELK found for each edge, as a list of points from source to target. */
export function edgeRoutes(laid: ElkNode): EdgeRoutes {
  const out: EdgeRoutes = {};
  const walk = (n: ElkNode) => {
    for (const e of n.edges ?? []) {
      const s = e.sections?.[0];
      if (!s) continue;
      out[e.id] = [s.startPoint, ...(s.bendPoints ?? []), s.endPoint].map((p): Point => ({
        x: p.x,
        y: p.y,
      }));
    }
    n.children?.forEach(walk);
  };
  walk(laid);
  return out;
}

/** Absolute rectangles for every node, summing parent offsets. */
export function absoluteRects(nodes: FlowNode[]): Map<string, Rect> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const out = new Map<string, Rect>();
  const resolve = (id: string): Rect | undefined => {
    const cached = out.get(id);
    if (cached) return cached;
    const n = byId.get(id);
    if (!n) return undefined;
    const parent = n.parentId ? resolve(n.parentId) : undefined;
    const rect = {
      x: (parent?.x ?? 0) + n.position.x,
      y: (parent?.y ?? 0) + n.position.y,
      ...nodeSize(n),
    };
    out.set(id, rect);
    return rect;
  };
  nodes.forEach((n) => resolve(n.id));
  return out;
}
