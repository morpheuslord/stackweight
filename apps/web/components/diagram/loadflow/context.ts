"use client";

import { createContext, useContext } from "react";
import type { Play } from "@/components/scaling/usePlay";
import type { Part } from "@/lib/scaling";
import type { LoadFlowNode } from "@/lib/diagram/loadflow";

export interface LoadFlowContextValue {
  nodes: ReadonlyMap<string, LoadFlowNode>;
  /** The driver whose path is drawn alone (hovered, or picked), or null for all traffic. */
  traced: string | null;
  /** Nodes and links on the traced driver's path; null when nothing is traced. */
  onTrace: { nodes: Set<string>; links: Set<string> } | null;
  /** Links that print their rate. */
  labelled: Set<string>;
  /** The largest share any resource has, so share bars use the width they have. */
  maxShare: number;
  peakFactor: number;
  /** What scales, by address, and the moment that is shown. */
  parts: Map<string, Part[]>;
  play: Play | null;
  /** Flow marks run along the traced links unless the person asked for reduced motion. */
  animate: boolean;
  hoverDriver: (driver: string | null) => void;
  toggleDriver: (driver: string) => void;
  selectResource: (address: string) => void;
}

export const LoadFlowContext = createContext<LoadFlowContextValue | null>(null);

export function useLoadFlow(): LoadFlowContextValue {
  const ctx = useContext(LoadFlowContext);
  if (!ctx) throw new Error("Load flow parts must render inside the load flow canvas");
  return ctx;
}
