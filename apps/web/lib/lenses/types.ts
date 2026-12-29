import type { Evaluation, GraphView, ReachLevel } from "../api/types";

export type LensId = "load" | "cost" | "bottlenecks" | "division" | "access" | "security";
/** The lenses every scan has, from the code alone. */
export const LENS_ORDER: LensId[] = ["load", "cost", "bottlenecks", "division", "access"];
export const LENS_LABEL: Record<LensId, string> = {
  load: "Load",
  cost: "Cost",
  bottlenecks: "Bottlenecks",
  division: "Division",
  access: "Access",
  security: "Security",
};

/** The lenses a scan has: Security only when the running cloud was read. */
export const lensesFor = (view: Pick<GraphView, "security"> | undefined): LensId[] =>
  view?.security ? [...LENS_ORDER, "security"] : LENS_ORDER;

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
  /** A share of the stack's traffic (no capacity figure), not a utilisation. */
  share?: boolean;
  /** Spoken and hover text when the printed label is short. */
  title?: string;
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

/** Who can reach a node, from the stack's own rules. */
export interface NodeReach {
  level: ReachLevel;
  word: string;
  /** Something about it is worth a look: the rule findings in one string. */
  finding?: string;
  /** Something about it is open that should not be. */
  urgent?: boolean;
}

export interface NodeStyle {
  bar?: NodeBar;
  cost?: NodeCost;
  reach?: NodeReach;
  /** Extra text on the node, for example its monthly cost. */
  label?: string;
  outline?: boolean;
  rank?: number;
  faded?: boolean;
  /** A quiet word in place of a bar, for example "no traffic". */
  note?: string;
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

/** The style of one drawn edge that stands for several links: the unfaded, widest of them. */
export function widest(styles: EdgeStyle[]): EdgeStyle {
  return styles.reduce<EdgeStyle>((best, s, i) => {
    if (i === 0) return s;
    if (Boolean(best.faded) !== Boolean(s.faded)) return best.faded ? s : best;
    return (s.width ?? 0) > (best.width ?? 0) ? s : best;
  }, {});
}
