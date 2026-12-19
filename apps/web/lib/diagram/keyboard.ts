export type Direction = "up" | "down" | "left" | "right";

export interface Box {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export const ARROW_DIRECTION: Record<string, Direction | undefined> = {
  ArrowUp: "up",
  ArrowDown: "down",
  ArrowLeft: "left",
  ArrowRight: "right",
};

/**
 * Picks the node to select when an arrow key is pressed: the nearest centre in that
 * direction, preferring nodes that line up with the current one. With no selection it
 * starts at the top-left node; at the edge of the diagram it stays put.
 */
export function nextInDirection(
  current: string | null,
  boxes: Box[],
  dir: Direction,
): string | null {
  const centre = (b: Box) => ({ x: b.x + b.width / 2, y: b.y + b.height / 2 });
  const from = boxes.find((b) => b.id === current);
  if (!from) {
    const first = [...boxes].sort((a, b) => a.y + a.x / 4 - (b.y + b.x / 4))[0];
    return first?.id ?? null;
  }
  const c = centre(from);
  let best: { id: string; score: number } | null = null;
  for (const b of boxes) {
    if (b.id === from.id) continue;
    const p = centre(b);
    const dx = p.x - c.x;
    const dy = p.y - c.y;
    const [primary, secondary] =
      dir === "left" ? [-dx, dy] : dir === "right" ? [dx, dy] : dir === "up" ? [-dy, dx] : [dy, dx];
    if (primary <= 1 || primary < Math.abs(secondary) / 2) continue;
    const score = primary + 2 * Math.abs(secondary);
    if (!best || score < best.score) best = { id: b.id, score };
  }
  return best?.id ?? from.id;
}
