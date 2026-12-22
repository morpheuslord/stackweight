import { percent } from "../format";
import { bandOf } from "./bands";
import type { Lens, LensStyles } from "./types";

export const BOTTLENECK_EDGE_COLOR = "var(--band-high)";

/**
 * Bottlenecks: resources over 90 percent outlined and ranked, the paths that feed them
 * highlighted, and everything under 60 percent (or unassessed) that is off those paths faded.
 */
export const bottlenecksLens: Lens = (evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const ranks = new Map<string, number>();
  for (const b of evaluation.load.bottlenecks) {
    if ((b.utilisation === null || b.utilisation > 0.9) && !ranks.has(b.address))
      ranks.set(b.address, ranks.size + 1);
  }
  // Walk upstream from every bottleneck to find the feeding paths.
  const incoming = new Map<string, string[]>();
  for (const e of view.edges) incoming.set(e.to, [...(incoming.get(e.to) ?? []), e.id]);
  const byId = new Map(view.edges.map((e) => [e.id, e]));
  const onPath = new Set<string>();
  const hotEdges = new Set<string>();
  const queue = [...ranks.keys()];
  while (queue.length) {
    const node = queue.shift() as string;
    for (const id of incoming.get(node) ?? []) {
      const edge = byId.get(id);
      if (!edge || hotEdges.has(id) || !(id in evaluation.load.edges)) continue;
      hotEdges.add(id);
      onPath.add(edge.from);
      queue.push(edge.from);
    }
  }
  for (const r of view.resources) {
    const rank = ranks.get(r.address);
    const u = evaluation.load.resources[r.address]?.peak_utilisation ?? null;
    // The meter stays, so the order of saturation reads against each resource's load.
    const bar = u !== null ? { value: u, band: bandOf(u), label: percent(u) } : undefined;
    if (rank) out.nodes[r.address] = { outline: true, rank, ...(bar ? { bar } : {}) };
    else if (!onPath.has(r.address) && (u === null || u < 0.6))
      out.nodes[r.address] = { faded: true, ...(bar ? { bar } : {}) };
    else if (bar) out.nodes[r.address] = { bar };
  }
  for (const e of view.edges) {
    out.edges[e.id] = hotEdges.has(e.id)
      ? { highlighted: true, color: BOTTLENECK_EDGE_COLOR }
      : { faded: true };
  }
  return out;
};
