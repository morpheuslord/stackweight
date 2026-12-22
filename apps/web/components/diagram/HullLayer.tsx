"use client";

import { ViewportPortal } from "@xyflow/react";
import type { SecurityGroup } from "@/lib/api/types";
import { convexHull, hullPath, type Rect } from "@/lib/diagram/hull";

/**
 * Security groups are not containment, so they draw as dashed hulls around their members
 * in flow coordinates, under the nodes.
 */
export function HullLayer({
  groups,
  rects,
}: {
  groups: SecurityGroup[];
  rects: Map<string, Rect>;
}) {
  const hulls = groups
    .map((g) => {
      const members = g.members.map((m) => rects.get(m)).filter((r): r is Rect => Boolean(r));
      if (!members.length) return null;
      const points = convexHull(members, 9);
      const left = Math.min(...points.map((p) => p.x));
      return {
        g,
        d: hullPath(points, 12),
        label: { x: left + 6, y: Math.max(...points.map((p) => p.y)) + 13 },
      };
    })
    .filter((h): h is NonNullable<typeof h> => h !== null);
  return (
    <ViewportPortal>
      <svg
        className="pointer-events-none absolute top-0 left-0 overflow-visible"
        style={{ zIndex: 0 }}
        aria-hidden
      >
        {hulls.map(({ g, d, label }) => (
          <g key={g.address}>
            <path
              d={d}
              fill="color-mix(in srgb, var(--ink) 3%, transparent)"
              stroke="var(--line-strong)"
              strokeWidth={1.2}
              strokeDasharray="5 4"
            />
            <text
              x={label.x}
              y={label.y}
              fontSize={11}
              fill="var(--ink-3)"
              fontFamily="var(--font-mono)"
              fontWeight={500}
            >
              {g.label}
            </text>
          </g>
        ))}
      </svg>
    </ViewportPortal>
  );
}
