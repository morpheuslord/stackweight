"use client";

import { ViewportPortal } from "@xyflow/react";
import type { SecurityGroup } from "@/lib/api/types";
import { convexHull, hullPath, type Rect } from "@/lib/diagram/hull";

/**
 * Security groups are not containment, so they draw as quiet dashed hulls around their
 * members in flow coordinates, under the nodes, with the group's name at the foot.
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
      const points = convexHull(members, 5);
      const left = Math.min(...points.map((p) => p.x));
      return {
        g,
        d: hullPath(points, 10),
        label: { x: left + 6, y: Math.max(...points.map((p) => p.y)) + 11 },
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
            <path d={d} fill="none" stroke="var(--line-2)" strokeWidth={1} strokeDasharray="3 3" />
            <text
              x={label.x}
              y={label.y}
              fontSize={9.5}
              fill="var(--ink-3)"
              fontFamily="var(--font-mono)"
            >
              {g.label}
            </text>
          </g>
        ))}
      </svg>
    </ViewportPortal>
  );
}
