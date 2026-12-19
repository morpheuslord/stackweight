"use client";

import { createContext, useContext } from "react";
import type { ResourceCost } from "@/lib/api/types";
import type { LensStyles } from "@/lib/lenses/types";

export interface DiagramContextValue {
  styles: LensStyles;
  costs: Record<string, ResourceCost>;
  /** Compare mode: per-address cost and utilisation change against the other scenario. */
  deltas: Record<string, { cost: number; utilisation: number | null }> | null;
  securityGroupLabels: Record<string, string>;
  toggleGroup: (groupId: string) => void;
  expandChip: (chipId: string) => void;
  collapsed: Set<string>;
}

export const DiagramContext = createContext<DiagramContextValue | null>(null);

export function useDiagram(): DiagramContextValue {
  const ctx = useContext(DiagramContext);
  if (!ctx) throw new Error("Diagram parts must render inside <Diagram>");
  return ctx;
}
