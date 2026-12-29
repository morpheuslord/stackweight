import type { EdgeStyle, LensId, LensStyles, NodeStyle } from "./types";

function pick<T>(
  order: LensId[],
  active: Set<LensId>,
  read: (id: LensId) => T | undefined,
): T | undefined {
  for (const id of order) {
    if (!active.has(id)) continue;
    const v = read(id);
    if (v !== undefined) return v;
  }
  return undefined;
}

/**
 * Merges the styles of the active lenses with fixed precedence:
 * edge width from Load, else Division, else Access; edge colour from Access where a step is
 * blocked or not known, then Division, then Bottlenecks, then Cost;
 * node bar from the first active of Load, Cost, Division, Bottlenecks; outline, rank and fading
 * from Bottlenecks.
 */
export function combine(
  activeList: LensId[],
  styles: Partial<Record<LensId, LensStyles>>,
): LensStyles {
  const active = new Set(activeList);
  const nodeIds = new Set<string>();
  const edgeIds = new Set<string>();
  for (const id of active) {
    Object.keys(styles[id]?.nodes ?? {}).forEach((k) => nodeIds.add(k));
    Object.keys(styles[id]?.edges ?? {}).forEach((k) => edgeIds.add(k));
  }
  const out: LensStyles = { nodes: {}, edges: {} };
  for (const n of nodeIds) {
    const get = (id: LensId): NodeStyle | undefined => styles[id]?.nodes[n];
    const style: NodeStyle = {};
    const bar = pick(["load", "cost", "division", "bottlenecks"], active, (id) => get(id)?.bar);
    const label = pick(["cost"], active, (id) => get(id)?.label);
    const cost = pick(["cost"], active, (id) => get(id)?.cost);
    const b = active.has("bottlenecks") ? get("bottlenecks") : undefined;
    if (bar) style.bar = bar;
    if (label) style.label = label;
    if (cost) style.cost = cost;
    const reach = pick(["security", "access"], active, (id) => get(id)?.reach);
    if (reach) style.reach = reach;
    if (active.size === 1 && (get("access")?.faded || get("security")?.faded)) style.faded = true;
    if (b?.outline) style.outline = true;
    if (b?.rank) style.rank = b.rank;
    if (b?.faded) style.faded = true;
    const note = pick(["load", "security", "access"], active, (id) => get(id)?.note);
    if (note && !style.bar) style.note = note;
    out.nodes[n] = style;
  }
  for (const e of edgeIds) {
    const get = (id: LensId): EdgeStyle | undefined => styles[id]?.edges[e];
    const style: EdgeStyle = {};
    const width = pick(["load", "division", "access", "security"], active, (id) => get(id)?.width);
    const color = pick(
      ["access", "security", "division", "bottlenecks", "cost"],
      active,
      (id) => get(id)?.color,
    );
    const label = pick(["access", "load", "cost", "division"], active, (id) => get(id)?.label);
    const dashed = pick(["access", "cost"], active, (id) => get(id)?.dashed);
    const b = active.has("bottlenecks") ? get("bottlenecks") : undefined;
    if (width !== undefined) style.width = width;
    if (color) style.color = color;
    if (label) style.label = label;
    if (dashed) style.dashed = true;
    if (b?.faded) style.faded = true;
    if (b?.highlighted) style.highlighted = true;
    out.edges[e] = style;
  }
  return out;
}
