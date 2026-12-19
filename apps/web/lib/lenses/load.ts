import { percent } from "../format";
import { bandOf } from "./bands";
import type { Lens, LensStyles } from "./types";

export const MIN_EDGE = 1.25;
export const MAX_EDGE = 7;

/** Load: edge width by operations per second, node bar by utilisation at peak with its band. */
export const loadLens: Lens = (evaluation) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  for (const [address, r] of Object.entries(evaluation.load.resources)) {
    if (r.peak_utilisation === null) continue;
    out.nodes[address] = {
      bar: {
        value: r.peak_utilisation,
        band: bandOf(r.peak_utilisation),
        label: percent(r.peak_utilisation),
      },
    };
  }
  const loads = Object.values(evaluation.load.edges);
  const max = Math.max(1, ...loads.map((e) => e.ops_per_second));
  for (const e of loads) {
    const t = Math.log10(1 + e.ops_per_second) / Math.log10(1 + max);
    out.edges[e.edge_id] = { width: MIN_EDGE + (MAX_EDGE - MIN_EDGE) * t, label: e.label };
  }
  return out;
};
