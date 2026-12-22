"use client";

import { useReactFlow, useStore } from "@xyflow/react";
import { Layers, Maximize, Minus, Plus } from "lucide-react";
import { Tooltip } from "@/components/ui/Tooltip";

interface DiagramControlsProps {
  anyCollapsed: boolean;
  onToggleZones: () => void;
}

/** Zoom out, the zoom level, zoom in, fit, and folding the zones: a floating tool strip. */
export function DiagramControls({ anyCollapsed, onToggleZones }: DiagramControlsProps) {
  const flow = useReactFlow();
  const zoom = useStore((s) => s.transform[2]);
  return (
    <div className="flex items-center gap-2">
      <div className="flex h-8 items-center rounded-control border border-line-2 bg-surface shadow-[var(--shadow-1)]">
        <button
          type="button"
          aria-label="Zoom out"
          className="icon-btn h-[30px] rounded-r-none"
          onClick={() => {
            void flow.zoomOut();
          }}
        >
          <Minus aria-hidden size={14} />
        </button>
        <span className="fig w-12 border-x border-line text-center text-caption" aria-live="polite">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          aria-label="Zoom in"
          className="icon-btn h-[30px] rounded-none"
          onClick={() => {
            void flow.zoomIn();
          }}
        >
          <Plus aria-hidden size={14} />
        </button>
        <Tooltip content="Fit the whole stack">
          <button
            type="button"
            aria-label="Fit"
            className="icon-btn h-[30px] rounded-l-none border-l border-line"
            onClick={() => {
              void flow.fitView({ padding: 0.06, duration: 250 });
            }}
          >
            <Maximize aria-hidden size={13} />
          </button>
        </Tooltip>
      </div>
      <Tooltip content={anyCollapsed ? "Expand every group" : "Fold the zones to one line each"}>
        <button
          type="button"
          aria-pressed={anyCollapsed}
          aria-label={anyCollapsed ? "Expand groups" : "Collapse zones"}
          onClick={onToggleZones}
          className="icon-btn bordered h-8 w-8 bg-surface shadow-[var(--shadow-1)] aria-pressed:bg-surface-3"
        >
          <Layers aria-hidden size={14} />
        </button>
      </Tooltip>
    </div>
  );
}
