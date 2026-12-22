"use client";

import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type EdgeProps } from "@xyflow/react";
import type { FlowEdge } from "@/lib/diagram/types";
import { useDiagram } from "./context";

/** An edge styled by the active lenses: width, colour, dash, label and fading. */
export function LoadEdge(props: EdgeProps<FlowEdge>) {
  const { styles } = useDiagram();
  const ids = props.data?.graphEdgeIds ?? [props.id];
  const style = ids.map((id) => styles.edges[id]).find(Boolean) ?? {};
  const [path, labelX, labelY] = getSmoothStepPath({ ...props, borderRadius: 10, offset: 18 });
  const color = style.color ?? "var(--line-strong)";
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        style={{
          stroke: color,
          strokeWidth: style.width ?? 1.25,
          strokeDasharray: style.dashed || props.data?.kind === "reference" ? "6 4" : undefined,
          // stroke-opacity, never opacity: an opacity change is composited on the GPU, which
          // gives each edge's small overflow-visible <svg> its own layer clipped to that box,
          // and Chrome then leaves stale copies of the edge behind while the diagram pans.
          strokeOpacity: style.faded ? 0.22 : 0.85,
          transition:
            "stroke-width var(--dur-meter) var(--ease-out), stroke-opacity var(--dur-meter)",
        }}
      />
      {style.label && !style.faded ? (
        <EdgeLabelRenderer>
          <span
            style={{
              transform: `translate(-50%, -50%) translate(${String(labelX)}px, ${String(labelY)}px)`,
            }}
            className="nodrag nopan pointer-events-none absolute rounded-[3px] border border-line-2 bg-surface px-1 font-mono text-[10px] whitespace-nowrap text-ink-2"
          >
            {style.label}
          </span>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
