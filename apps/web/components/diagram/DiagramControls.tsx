"use client";

import { useReactFlow } from "@xyflow/react";
import { Maximize, Minus, Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import type { GraphResource } from "@/lib/api/types";
import { DiagramSearch } from "./DiagramSearch";

interface DiagramControlsProps {
  resources: GraphResource[];
  onFound: (address: string) => void;
  anyCollapsed: boolean;
  onToggleZones: () => void;
}

/** Search, zoom, fit and fold controls for the diagram. */
export function DiagramControls({
  resources,
  onFound,
  anyCollapsed,
  onToggleZones,
}: DiagramControlsProps) {
  const flow = useReactFlow();
  return (
    <div className="ml-auto flex items-center gap-1.5">
      <DiagramSearch resources={resources} onFound={onFound} />
      <Button
        size="sm"
        variant="ghost"
        aria-label="Zoom in"
        onClick={() => {
          void flow.zoomIn();
        }}
      >
        <Plus aria-hidden size={14} />
      </Button>
      <Button
        size="sm"
        variant="ghost"
        aria-label="Zoom out"
        onClick={() => {
          void flow.zoomOut();
        }}
      >
        <Minus aria-hidden size={14} />
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          void flow.fitView({ padding: 0.06, duration: 250 });
        }}
      >
        <Maximize aria-hidden size={14} />
        Fit
      </Button>
      <Button size="sm" onClick={onToggleZones}>
        {anyCollapsed ? "Expand groups" : "Collapse zones"}
      </Button>
    </div>
  );
}
