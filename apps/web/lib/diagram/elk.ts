import type { ElkExtendedEdge, ElkNode } from "elkjs/lib/elk-api";
import type { Rect } from "./hull";
import { NODE_SIZE, type FlowEdge, type FlowNode, type GroupKind } from "./types";

const GROUP_PADDING: Record<GroupKind, string> = {
  provider: "[top=34,left=14,bottom=14,right=14]",
  region: "[top=34,left=14,bottom=14,right=14]",
  network: "[top=36,left=16,bottom=16,right=16]",
  zone: "[top=34,left=14,bottom=14,right=14]",
  subnet: "[top=30,left=12,bottom=12,right=12]",
};

export const ROOT_OPTIONS: Record<string, string> = {
  "elk.algorithm": "layered",
  "elk.direction": "RIGHT",
  "elk.hierarchyHandling": "INCLUDE_CHILDREN",
  "elk.layered.spacing.nodeNodeBetweenLayers": "64",
  "elk.spacing.nodeNode": "26",
  "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
  "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
  "elk.spacing.componentComponent": "40",
};

function sizeOf(n: FlowNode): { width: number; height: number } {
  if (n.type === "group") return { width: 0, height: 0 };
  return NODE_SIZE[n.type];
}

/** Builds the nested ELK graph: children under their group, every edge on the root. */
export function toElkGraph(nodes: FlowNode[], edges: FlowEdge[]): ElkNode {
  const root: ElkNode = { id: "root", layoutOptions: ROOT_OPTIONS, children: [], edges: [] };
  const byId = new Map<string, ElkNode>();
  for (const n of nodes) {
    const elk: ElkNode = { id: n.id, ...sizeOf(n) };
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
    const size =
      n.type === "group" ? { width: n.width ?? 0, height: n.height ?? 0 } : NODE_SIZE[n.type];
    const rect = {
      x: (parent?.x ?? 0) + n.position.x,
      y: (parent?.y ?? 0) + n.position.y,
      ...size,
    };
    out.set(id, rect);
    return rect;
  };
  nodes.forEach((n) => resolve(n.id));
  return out;
}
