import { describe, expect, it } from "vitest";
import { convexHull, hullPath, type Point, type Rect } from "@/lib/diagram/hull";

function inside(p: Point, poly: Point[]): boolean {
  // Convex polygon in counter-clockwise order: point is left of (or on) every edge.
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i] as Point;
    const b = poly[(i + 1) % poly.length] as Point;
    const cross = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
    if (cross < -1e-9) return false;
  }
  return true;
}

describe("convexHull", () => {
  const rects: Rect[] = [
    { x: 0, y: 0, width: 100, height: 40 },
    { x: 160, y: 90, width: 100, height: 40 },
    { x: 40, y: 200, width: 100, height: 40 },
  ];

  it("hull encloses all member rects", () => {
    const hull = convexHull(rects, 8);
    for (const r of rects) {
      for (const p of [
        { x: r.x, y: r.y },
        { x: r.x + r.width, y: r.y },
        { x: r.x, y: r.y + r.height },
        { x: r.x + r.width, y: r.y + r.height },
      ]) {
        expect(inside(p, hull)).toBe(true);
      }
    }
  });

  it("adds the padding around a single rect", () => {
    const hull = convexHull([{ x: 10, y: 10, width: 20, height: 20 }], 5);
    const xs = hull.map((p) => p.x);
    expect(Math.min(...xs)).toBe(5);
    expect(Math.max(...xs)).toBe(35);
  });

  it("returns an empty hull for no rects and a closed path otherwise", () => {
    expect(convexHull([])).toEqual([]);
    expect(hullPath(convexHull(rects))).toMatch(/^M.*Z$/);
  });
});
