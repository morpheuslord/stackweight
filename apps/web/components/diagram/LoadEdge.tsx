"use client";

import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type EdgeProps } from "@xyflow/react";
import { cn } from "@/lib/cn";
import { arrowHead, roundedPath } from "@/lib/diagram/labels";
import type { FlowEdge } from "@/lib/diagram/types";
import { COST_EDGE_COLOR } from "@/lib/lenses/cost";
import { widest } from "@/lib/lenses/types";
import { useDiagram } from "./context";

/**
 * An edge on its orthogonal route, styled by the active lenses: width, colour, dash, label
 * and fading. The label sits where the layout found room for it, off the nodes.
 */
export function LoadEdge(props: EdgeProps<FlowEdge>) {
  const { styles, routes, labelAt, labels } = useDiagram();
  const ids = props.data?.graphEdgeIds ?? [props.id];
  // Several links can share one drawn edge: the busiest of them sets its style.
  const style = widest(ids.flatMap((id) => styles.edges[id] ?? []));
  const route = routes[props.id];
  const [fallback, fx, fy] = getSmoothStepPath({ ...props, borderRadius: 8, offset: 16 });
  const path = route && route.length > 1 ? roundedPath(route, 7) : fallback;
  const head = route && route.length > 1 ? arrowHead(route, 6) : "";
  // Without a route (layout failed) the label sits mid-edge; with one, only where it fits.
  const at = route ? labelAt[props.id] : { x: fx, y: fy };
  const color = style.color ?? "var(--line-strong)";
  const money = style.color === COST_EDGE_COLOR;
  // stroke-opacity, never opacity: an opacity change is composited on the GPU, which gives
  // each edge's small overflow-visible <svg> its own layer clipped to that box, and Chrome
  // then leaves stale copies of the edge behind while the diagram pans.
  const strokeOpacity = style.faded ? 0.22 : 0.85;
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        style={{
          stroke: color,
          strokeWidth: style.width ?? 1.25,
          strokeLinecap: "round",
          strokeDasharray: style.dashed || props.data?.kind === "reference" ? "5 4" : undefined,
          strokeOpacity,
          transition:
            "stroke-width var(--dur-meter) var(--ease-out), stroke-opacity var(--dur-meter)",
        }}
      />
      {head ? (
        <path
          d={head}
          aria-hidden
          className="react-flow__edge-arrow"
          style={{ fill: color, fillOpacity: strokeOpacity, stroke: "none" }}
        />
      ) : null}
      {at && labels.get(props.id) && !style.faded ? (
        <EdgeLabelRenderer>
          <span
            style={{
              transform: `translate(-50%, -50%) translate(${String(at.x)}px, ${String(at.y)}px)`,
            }}
            className={cn(
              "nodrag nopan pointer-events-none absolute rounded-[3px] border bg-canvas px-1 font-mono text-[10px] leading-[14px] font-medium whitespace-nowrap",
              money
                ? "border-[color-mix(in_srgb,var(--warn)_45%,transparent)] text-warn"
                : "border-line text-ink-2",
            )}
          >
            {labels.get(props.id)}
          </span>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
