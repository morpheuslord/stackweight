"use client";

import { createContext, useContext } from "react";
import type { ResourceCost } from "@/lib/api/types";
import type { EdgeRoutes, Point } from "@/lib/diagram/types";
import type { Play } from "@/components/scaling/usePlay";
import type { Part } from "@/lib/scaling";
import type { LensId, LensStyles } from "@/lib/lenses/types";

export interface DiagramContextValue {
  styles: LensStyles;
  lenses: LensId[];
  costs: Record<string, ResourceCost>;
  /** Compare mode: per-address cost and utilisation change against the other scenario. */
  deltas: Record<string, { cost: number; utilisation: number | null }> | null;
  securityGroupLabels: Record<string, string>;
  toggleGroup: (groupId: string) => void;
  expandChip: (chipId: string) => void;
  collapsed: Set<string>;
  /** Orthogonal routes from the layout, by flow edge id. */
  routes: EdgeRoutes;
  /** Where each edge label sits, clear of the nodes, by flow edge id. */
  labelAt: Record<string, Point>;
  /** What scales, by address, and the moment of the load that is shown. */
  parts: Map<string, Part[]>;
  play: Play | null;
  /** The label text printed per flow edge (equal runs merged, busiest few only). */
  labels: Map<string, string>;
}

export const DiagramContext = createContext<DiagramContextValue | null>(null);

export function useDiagram(): DiagramContextValue {
  const ctx = useContext(DiagramContext);
  if (!ctx) throw new Error("Diagram parts must render inside <Diagram>");
  return ctx;
}
