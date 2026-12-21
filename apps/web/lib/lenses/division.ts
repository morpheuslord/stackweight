import { seriesColor } from "./bands";
import type { Lens, LensStyles } from "./types";

/** Division: edges coloured by their dominant action, node bars split by driver (or action) share. */
export const divisionLens: Lens = (evaluation) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const { division } = evaluation.load;
  const actionColor = (a: string): string => seriesColor(Math.max(0, division.actions.indexOf(a)));
  const driverColor = (d: string): string => seriesColor(Math.max(0, division.drivers.indexOf(d)));
  const loads = Object.values(evaluation.load.edges);
  const max = Math.max(1, ...loads.map((e) => e.ops_per_second));
  for (const e of loads) {
    const [top] = Object.entries(e.by_action).sort((a, b) => b[1] - a[1]);
    if (!top) continue;
    out.edges[e.edge_id] = {
      color: actionColor(top[0]),
      label: top[0],
      width: 1.25 + 4 * (Math.log10(1 + e.ops_per_second) / Math.log10(1 + max)),
    };
  }
  for (const resource of division.resources) {
    const links = division.links.filter((l) => l.resource === resource);
    const total = links.reduce((s, l) => s + l.ops_per_second, 0);
    if (total <= 0) continue;
    // Split by driver; links without one are split by action instead.
    const shares = new Map<string, { ops: number; color: string }>();
    for (const l of links) {
      const key = l.driver ?? l.action;
      const color = l.driver === null ? actionColor(l.action) : driverColor(l.driver);
      shares.set(key, { ops: (shares.get(key)?.ops ?? 0) + l.ops_per_second, color });
    }
    const segments = [...shares].map(([key, { ops, color }]) => ({
      key,
      share: ops / total,
      color,
    }));
    const lead = [...segments].sort((a, b) => b.share - a.share)[0];
    out.nodes[resource] = {
      bar: {
        value: 1,
        segments,
        label: lead ? `${lead.key} ${String(Math.round(lead.share * 100))}%` : "",
      },
    };
  }
  return out;
};
