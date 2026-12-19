import type { Edge, Node } from "@xyflow/react";
import type { ExternalNode, GraphResource } from "../api/types";

export type GroupKind = "provider" | "region" | "network" | "zone" | "subnet";

export interface GroupData extends Record<string, unknown> {
  kind: GroupKind;
  label: string;
  depth: number;
  memberCount: number;
}

export interface ResourceData extends Record<string, unknown> {
  resource: GraphResource;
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

export const NODE_SIZE = {
  resource: { width: 184, height: 68 },
  derived: { width: 184, height: 68 },
  external: { width: 132, height: 52 },
  chip: { width: 168, height: 40 },
} as const;
