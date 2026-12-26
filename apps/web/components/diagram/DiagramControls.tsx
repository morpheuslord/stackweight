"use client";

import { useReactFlow, useViewportStore } from "@xyflow/react";
import { Layers, Maximize, Minus, Plus } from "lucide-react";
import { Tooltip } from "@/components/ui/Tooltip";

interface DiagramControlsProps {
  anyCollapsed: boolean;
  /** Folding zones only means something while the frames are drawn. */
  canFold: boolean;
  onToggleZones: () => void;
  onFit: () => void;
}

const GROUP =
  "flex h-8 items-center overflow-hidden rounded-control border border-line-2 bg-surface shadow-[var(--shadow-1)]";
const BTN = "icon-btn h-[30px] w-[30px] rounded-none";

/** Zoom out, the zoom level, zoom in, fit, and folding the zones: a floating tool strip. */
export function DiagramControls({
  anyCollapsed,
  canFold,
  onToggleZones,
  onFit,
}: DiagramControlsProps) {
  const flow = useReactFlow();
  const zoom = useViewportStore((s) => s.transform[2]);
  return (
    <div className="flex items-center gap-2">
      <div className={GROUP}>
        <button
          type="button"
          aria-label="Zoom out"
          className={BTN}
          onClick={() => {
            void flow.zoomOut({ duration: 150 });
          }}
        >
          <Minus aria-hidden size={14} />
        </button>
        <button
          type="button"
          aria-label={`Zoom ${String(Math.round(zoom * 100))}%, press for 100%`}
          className="fig h-[30px] w-[46px] border-x border-line text-center text-[11.5px] text-ink-2 hover:bg-surface-3"
          onClick={() => {
            void flow.zoomTo(1, { duration: 150 });
          }}
        >
          <span aria-live="polite">{Math.round(zoom * 100)}%</span>
        </button>
        <button
          type="button"
          aria-label="Zoom in"
          className={BTN}
          onClick={() => {
            void flow.zoomIn({ duration: 150 });
          }}
        >
          <Plus aria-hidden size={14} />
        </button>
        <Tooltip content="Fit the whole stack">
          <button
            type="button"
            aria-label="Fit"
            className={`${BTN} border-l border-line`}
            onClick={onFit}
          >
            <Maximize aria-hidden size={13} />
          </button>
        </Tooltip>
      </div>
      {canFold ? (
        <Tooltip content={anyCollapsed ? "Expand every group" : "Fold the zones to one line each"}>
          <button
            type="button"
            aria-pressed={anyCollapsed}
            aria-label={anyCollapsed ? "Expand groups" : "Collapse zones"}
            onClick={onToggleZones}
            className={`${GROUP} w-8 justify-center text-ink-2 hover:text-ink aria-pressed:bg-surface-3`}
          >
            <Layers aria-hidden size={14} />
          </button>
        </Tooltip>
      ) : null}
    </div>
  );
}
