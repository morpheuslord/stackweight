import type { Evaluation, GraphView } from "../api/types";

export type LensId = "load" | "cost" | "bottlenecks" | "division";
export const LENS_ORDER: LensId[] = ["load", "cost", "bottlenecks", "division"];
export const LENS_LABEL: Record<LensId, string> = {
  load: "Load",
  cost: "Cost",
  bottlenecks: "Bottlenecks",
  division: "Division",
};

export type Band = "low" | "mid" | "high";

export interface BarSegment {
  key: string;
  share: number;
  color: string;
}

export interface NodeBar {
  /** 0..1 fills the bar; above 1 overflows (utilisation past capacity). */
  value: number;
  label: string;
  band?: Band;
  segments?: BarSegment[];
}

/** Cost on a node: its monthly figure, its share of the largest, and how fully it is priced. */
export interface NodeCost {
  monthly: number;
  /** 0..1 of the largest monthly cost in the stack. */
  share: number;
  /** "partial": a figure with a part not priced; "unknown": no figure at all. */
  state: "priced" | "partial" | "unknown";
  /** What is missing, for a partial or unknown figure. */
  note?: string;
}

export interface NodeStyle {
  bar?: NodeBar;
  cost?: NodeCost;
  /** Extra text on the node, for example its monthly cost. */
  label?: string;
  outline?: boolean;
  rank?: number;
  faded?: boolean;
}

export interface EdgeStyle {
  width?: number;
  color?: string;
  dashed?: boolean;
  label?: string;
  faded?: boolean;
  highlighted?: boolean;
}

export interface LensStyles {
  nodes: Record<string, NodeStyle>;
  edges: Record<string, EdgeStyle>;
}

export type Lens = (evaluation: Evaluation, view: GraphView) => LensStyles;
