import type { Edge, Node } from "@xyflow/react";
import type { ExternalNode, GraphResource } from "../api/types";

export type GroupKind = "provider" | "region" | "network" | "zone" | "subnet";

export interface GroupData extends Record<string, unknown> {
  kind: GroupKind;
  label: string;
  /** The id the label stands for (provider name, zone or network id). */
  key: string;
  depth: number;
  memberCount: number;
}

/** How much room a resource takes: data stores are larger, single-line parts are compact. */
export type NodeSize = "standard" | "large" | "compact";

export interface ResourceData extends Record<string, unknown> {
  resource: GraphResource;
  size: NodeSize;
  /** It scales, so it has a row for its rack. */
  rack?: boolean;
}

export interface ExternalData extends Record<string, unknown> {
  external: ExternalNode;
}

export interface ChipData extends Record<string, unknown> {
  kind: "free" | "collapsed";
  label: string;
  count: number;
  monthly: number;
  /** For "collapsed": the group it stands for. For "free": the group it sits in. */
  groupId: string;
  members: string[];
  /** Something inside scales, so it has a row for the rack of all of it. */
  rack?: boolean;
}

export type GroupNode = Node<GroupData, "group">;
export type ResourceNode = Node<ResourceData, "resource" | "derived">;
export type ExternalFlowNode = Node<ExternalData, "external">;
export type ChipNode = Node<ChipData, "chip">;
export type FlowNode = GroupNode | ResourceNode | ExternalFlowNode | ChipNode;

export interface FlowEdgeData extends Record<string, unknown> {
  /** Graph edge ids this flow edge stands for (several when a group is collapsed). */
  graphEdgeIds: string[];
  crossesZone: boolean;
  kind: string;
}

export type FlowEdge = Edge<FlowEdgeData>;

/**
 * How the diagram is drawn: containment frames, request-flow layers only, the traffic the
 * load definition sends from entry to output, that load played over time, one request step by
 * step, or a table.
 */
export type ViewMode = "network" | "flow" | "loadflow" | "overtime" | "requests" | "flat";

/** The views laid out from the stack graph (frames or flow layers). */
export type GraphMode = "network" | "flow";

export const RESOURCE_SIZE: Record<NodeSize, { width: number; height: number }> = {
  standard: { width: 132, height: 62 },
  large: { width: 156, height: 76 },
  compact: { width: 144, height: 30 },
};

/** The row of a part that scales. */
export const RACK_ROW = 21;

export const NODE_SIZE = {
  resource: RESOURCE_SIZE.standard,
  derived: RESOURCE_SIZE.standard,
  external: { width: 112, height: 36 },
  chip: { width: 120, height: 28 },
} as const;

/** A folded frame in which something scales: a rack for all of it and the count under its name. */
export const CHIP_WITH_RACK = { width: 144, height: NODE_SIZE.chip.height + RACK_ROW + 4 };

/** The external pill grows with its label. */
export function externalWidth(label: string): number {
  return Math.max(84, Math.round(44 + label.length * 7));
}

/** The box a node takes on the canvas (groups take the size the layout gave them). */
export function nodeSize(n: FlowNode): { width: number; height: number } {
  switch (n.type) {
    case "group":
      return { width: n.width ?? 0, height: n.height ?? 0 };
    case "resource":
    case "derived": {
      const size = RESOURCE_SIZE[n.data.size];
      return n.data.rack ? { ...size, height: size.height + RACK_ROW } : size;
    }
    case "external":
      return { width: externalWidth(n.data.external.label), height: NODE_SIZE.external.height };
    default:
      return n.data.rack ? CHIP_WITH_RACK : NODE_SIZE.chip;
  }
}

export interface Point {
  x: number;
  y: number;
}

/** Laid-out edges: orthogonal routes in flow coordinates, by flow edge id. */
export type EdgeRoutes = Record<string, Point[]>;
