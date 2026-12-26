import { createContext, useContext } from "react";
import type { MarkKind } from "@/components/history/parts";
import type { EdgeRoutes, Point } from "@/lib/diagram/types";
import type { Limit, ScalingChange } from "@/lib/api/types";

/** What one resource shows on the canvas. */
export interface NodeFace {
  /** `change`: price before and after. `load`: how full its fullest limit is. */
  mode: "change" | "load";
  kind: MarkKind;
  before_usd: number | null;
  after_usd: number | null;
  inBefore: boolean;
  inAfter: boolean;
  /** With `change`, whether both prices show or only this side's. */
  both: boolean;
  limit: Limit | null;
  /** The same limit before the corrections, when it moved. */
  was: Limit | null;
  /** Numbers of the corrections that went in here. */
  fixes: number[];
  /** How it scales on both sides, where that differs. */
  scaling?: ScalingChange | null;
}

export interface EdgeFace {
  state: "added" | "removed" | "same";
  width: number;
  /** Leads to a part that is over its limit. */
  hot: boolean;
  label: string | null;
}

export interface CanvasContext {
  faces: Record<string, NodeFace>;
  edges: Record<string, EdgeFace>;
  routes: EdgeRoutes;
  labelAt: Record<string, Point>;
  /** Deployments in a cloud, for its frame's label. */
  deployments: Record<string, string>;
}

const Ctx = createContext<CanvasContext | null>(null);
export const CanvasProvider = Ctx.Provider;

export function useCanvas(): CanvasContext {
  const c = useContext(Ctx);
  if (!c) throw new Error("a canvas node needs its canvas");
  return c;
}
