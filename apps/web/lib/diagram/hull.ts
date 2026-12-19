export interface Point {
  x: number;
  y: number;
}

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

const cross = (o: Point, a: Point, b: Point): number =>
  (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);

/**
 * Convex hull (Andrew's monotone chain) around rectangles grown by `padding`.
 * Returns the points counter-clockwise in screen coordinates' maths orientation.
 */
export function convexHull(rects: Rect[], padding = 8): Point[] {
  const pts: Point[] = [];
  for (const r of rects) {
    const x0 = r.x - padding;
    const y0 = r.y - padding;
    const x1 = r.x + r.width + padding;
    const y1 = r.y + r.height + padding;
    pts.push({ x: x0, y: y0 }, { x: x1, y: y0 }, { x: x1, y: y1 }, { x: x0, y: y1 });
  }
  if (pts.length <= 1) return pts;
  pts.sort((a, b) => a.x - b.x || a.y - b.y);
  const lower: Point[] = [];
  for (const p of pts) {
    while (
      lower.length >= 2 &&
      cross(lower[lower.length - 2] as Point, lower[lower.length - 1] as Point, p) <= 0
    )
      lower.pop();
    lower.push(p);
  }
  const upper: Point[] = [];
  for (const p of [...pts].reverse()) {
    while (
      upper.length >= 2 &&
      cross(upper[upper.length - 2] as Point, upper[upper.length - 1] as Point, p) <= 0
    )
      upper.pop();
    upper.push(p);
  }
  return [...lower.slice(0, -1), ...upper.slice(0, -1)];
}

/** SVG path through the hull with corners rounded by up to `radius`. */
export function hullPath(points: Point[], radius = 10): string {
  const n = points.length;
  if (n === 0) return "";
  const parts: string[] = [];
  for (let i = 0; i < n; i++) {
    const prev = points[(i - 1 + n) % n] as Point;
    const cur = points[i] as Point;
    const next = points[(i + 1) % n] as Point;
    const d1 = Math.hypot(cur.x - prev.x, cur.y - prev.y) || 1;
    const d2 = Math.hypot(next.x - cur.x, next.y - cur.y) || 1;
    const r1 = Math.min(radius, d1 / 2);
    const r2 = Math.min(radius, d2 / 2);
    const a = { x: cur.x + ((prev.x - cur.x) * r1) / d1, y: cur.y + ((prev.y - cur.y) * r1) / d1 };
    const b = { x: cur.x + ((next.x - cur.x) * r2) / d2, y: cur.y + ((next.y - cur.y) * r2) / d2 };
    parts.push(
      `${i === 0 ? "M" : "L"}${a.x.toFixed(1)},${a.y.toFixed(1)} Q${cur.x.toFixed(1)},${cur.y.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}`,
    );
  }
  return `${parts.join(" ")} Z`;
}
