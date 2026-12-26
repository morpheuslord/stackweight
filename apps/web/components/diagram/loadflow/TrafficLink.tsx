"use client";

import { EdgeLabelRenderer, type Edge, type EdgeProps } from "@xyflow/react";
import { cn } from "@/lib/cn";
import { operationName } from "@/lib/dimensions";
import { percent } from "@/lib/format";
import {
  labelPoint,
  linkEnds,
  linkLabel,
  linkPath,
  linkWidth,
  LINK_MIN,
  type LoadFlowLink,
} from "@/lib/diagram/loadflow";
import { useLoadFlow } from "./context";

export interface TrafficLinkData extends Record<string, unknown> {
  link: LoadFlowLink;
  /** The busiest link's rate, so a traced driver's share is drawn on the same scale. */
  max: number;
  min: number;
}

export type TrafficFlowEdge = Edge<TrafficLinkData, "traffic">;

/**
 * Traffic between two ends: a band as wide as its requests per second (log scale), stacked
 * at each end like a Sankey. While a driver is traced, its links narrow to its own share and
 * carry flow marks; the others recede with stroke-opacity (never CSS opacity, which leaves
 * stale copies behind in Chrome while panning).
 */
export function TrafficLink({ id, data }: EdgeProps<TrafficFlowEdge>) {
  const { nodes, traced, onTrace, labelled, animate } = useLoadFlow();
  if (!data) return null;
  const { link, max, min } = data;
  const ends = linkEnds(link, nodes);
  if (!ends) return null;
  const path = linkPath(ends.from, ends.to);
  const on = onTrace?.links.has(link.id) ?? false;
  const dim = onTrace !== null && !on;
  const value = traced && on ? (link.by_driver[traced] ?? 0) : link.per_second;
  const width =
    link.kind === "data"
      ? link.width
      : traced && on
        ? Math.max(LINK_MIN, linkWidth(value, max, min))
        : link.width;
  const data_ = link.kind === "data";
  const opacity = dim ? 0.06 : on ? 0.42 : data_ ? 0.55 : 0.2;
  const share = link.divided === null || traced ? "" : ` · ${percent(link.divided)}`;
  const label = labelled.has(link.id) && !dim ? `${linkLabel(link, value)}${share}` : null;
  const mid = labelPoint(ends.from, ends.to);
  return (
    <>
      <path
        id={id}
        d={path}
        fill="none"
        className="react-flow__edge-path"
        style={{
          stroke: data_ ? "var(--ink-3)" : "var(--ink)",
          strokeWidth: width,
          strokeOpacity: opacity,
          strokeDasharray: data_ ? "4 3" : undefined,
          strokeLinecap: "butt",
          transition: "stroke-width var(--dur-meter) var(--ease-out), stroke-opacity 150ms",
        }}
      >
        <title>
          {`${linkLabel(link)} ${link.operations.map(operationName).join(", ")}`}
          {traced && on ? `, ${linkLabel(link, value)} from ${traced}` : ""}
          {link.rules.length ? `. ${link.rules.join("; ")}` : ""}
        </title>
      </path>
      {on && animate && !data_ ? (
        <path
          d={path}
          fill="none"
          aria-hidden
          className="lf-flow pointer-events-none"
          style={{
            stroke: "var(--paper)",
            strokeWidth: Math.max(1.5, Math.min(3, width / 3)),
            strokeOpacity: 0.9,
            strokeDasharray: "2 14",
            strokeLinecap: "round",
          }}
        />
      ) : null}
      {label ? (
        <EdgeLabelRenderer>
          <span
            style={{
              transform: `translate(-50%, -50%) translate(${String(mid.x)}px, ${String(mid.y)}px)`,
            }}
            className={cn(
              "nodrag nopan pointer-events-none absolute rounded-[3px] border bg-canvas px-1 font-mono text-[10px] leading-[14px] font-medium whitespace-nowrap",
              on ? "border-ink-3 text-ink" : "border-line text-ink-2",
            )}
          >
            {label}
          </span>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
