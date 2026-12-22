import type { Rect } from "./hull";
import type { EdgeRoutes, Point } from "./types";

/** Size of an edge label: 10px IBM Plex Mono with 4px padding and a hairline border. */
export function labelSize(text: string): { width: number; height: number } {
  return { width: Math.ceil(text.length * 6.05 + 10), height: 16 };
}

const overlaps = (a: Rect, b: Rect, gap = 2) =>
  a.x < b.x + b.width + gap &&
  a.x + a.width + gap > b.x &&
  a.y < b.y + b.height + gap &&
  a.y + a.height + gap > b.y;

/**
 * Places edge labels on their routes without covering a resource or another label. Each
 * label tries points along its route's segments, longest segment first, and takes the first
 * free one; a label with no free spot is left off (the inspector still has the figure).
 * Returns label centres by flow edge id.
 */
export function placeLabels(
  labels: { edgeId: string; text: string }[],
  routes: EdgeRoutes,
  obstacles: Rect[],
): Record<string, Point> {
  const placed: Rect[] = [];
  const out: Record<string, Point> = {};
  // Short routes have the fewest places to go: place them first.
  const ordered = [...labels].sort(
    (a, b) => routeLength(routes[a.edgeId]) - routeLength(routes[b.edgeId]),
  );
  for (const { edgeId, text } of ordered) {
    const pts = routes[edgeId];
    if (!pts || pts.length < 2) continue;
    const size = labelSize(text);
    const segs = pts
      .slice(0, -1)
      .map((a, i) => ({ a, b: pts[i + 1] as Point }))
      .map((s) => ({ ...s, len: Math.abs(s.a.x - s.b.x) + Math.abs(s.a.y - s.b.y) }))
      .sort((x, y) => y.len - x.len);
    let chosen: Point | null = null;
    for (const s of segs) {
      for (const t of [0.5, 0.35, 0.65, 0.2, 0.8]) {
        const c = { x: s.a.x + (s.b.x - s.a.x) * t, y: s.a.y + (s.b.y - s.a.y) * t };
        const box = {
          x: c.x - size.width / 2,
          y: c.y - size.height / 2,
          width: size.width,
          height: size.height,
        };
        if (obstacles.some((r) => overlaps(box, r)) || placed.some((r) => overlaps(box, r)))
          continue;
        chosen = c;
        placed.push(box);
        break;
      }
      if (chosen) break;
    }
    if (chosen) out[edgeId] = chosen;
  }
  return out;
}

function routeLength(pts: Point[] | undefined): number {
  if (!pts) return Infinity;
  let s = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i] as Point;
    const b = pts[i + 1] as Point;
    s += Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
  }
  return s;
}

/** An orthogonal route as an SVG path with its corners rounded by up to `radius`. */
export function roundedPath(pts: Point[], radius = 6): string {
  if (pts.length === 0) return "";
  const first = pts[0] as Point;
  const parts = [`M${first.x.toFixed(1)},${first.y.toFixed(1)}`];
  for (let i = 1; i < pts.length - 1; i++) {
    const prev = pts[i - 1] as Point;
    const cur = pts[i] as Point;
    const next = pts[i + 1] as Point;
    const d1 = Math.hypot(cur.x - prev.x, cur.y - prev.y) || 1;
    const d2 = Math.hypot(next.x - cur.x, next.y - cur.y) || 1;
    const r = Math.min(radius, d1 / 2, d2 / 2);
    const a = { x: cur.x + ((prev.x - cur.x) * r) / d1, y: cur.y + ((prev.y - cur.y) * r) / d1 };
    const b = { x: cur.x + ((next.x - cur.x) * r) / d2, y: cur.y + ((next.y - cur.y) * r) / d2 };
    parts.push(
      `L${a.x.toFixed(1)},${a.y.toFixed(1)}`,
      `Q${cur.x.toFixed(1)},${cur.y.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}`,
    );
  }
  const last = pts[pts.length - 1] as Point;
  parts.push(`L${last.x.toFixed(1)},${last.y.toFixed(1)}`);
  return parts.join(" ");
}

/** A small arrowhead at the end of a route, pointing along its last segment. */
export function arrowHead(pts: Point[], size = 6): string {
  const end = pts[pts.length - 1];
  const prev = pts[pts.length - 2];
  if (!end || !prev) return "";
  const dx = end.x - prev.x;
  const dy = end.y - prev.y;
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len;
  const uy = dy / len;
  const bx = end.x - ux * size;
  const by = end.y - uy * size;
  const w = size * 0.6;
  return `M${(bx - uy * w).toFixed(1)},${(by + ux * w).toFixed(1)} L${end.x.toFixed(1)},${end.y.toFixed(1)} L${(bx + uy * w).toFixed(1)},${(by - ux * w).toFixed(1)} Z`;
}
