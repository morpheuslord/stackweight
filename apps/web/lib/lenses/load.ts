import { count, percent } from "../format";
import { trafficByResource } from "../diagram/loadflow";
import { partsOf, peakWords } from "../scaling";
import { bandOf } from "./bands";
import type { Lens, LensStyles } from "./types";

/** Edge widths: a hairline for the quietest path, a little over 2px for the busiest. */
export const MIN_EDGE = 1;
export const MAX_EDGE = 2.6;

/**
 * Load: edge width by operations per second; node bar by utilisation at peak with its band.
 * A resource with no capacity figure shows its share of the stack's traffic instead ("12% ·
 * 53/s", a neutral bar), so the distribution of load stays visible. A resource no traffic
 * reaches says so quietly; free ones stay as they are.
 */
export const loadLens: Lens = (evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const parts = partsOf(evaluation.scaling, null, evaluation.load);
  for (const [address, r] of Object.entries(evaluation.load.resources)) {
    if (r.peak_utilisation === null) continue;
    const scaled = peakWords(parts.get(address));
    out.nodes[address] = {
      bar: {
        value: r.peak_utilisation,
        band: bandOf(r.peak_utilisation),
        label: percent(r.peak_utilisation),
        ...(scaled ? { title: `${percent(r.peak_utilisation)} at peak, ${scaled}` } : {}),
      },
    };
  }
  const traffic = trafficByResource(evaluation.load);
  const total = view.resources.reduce((s, r) => s + (traffic.get(r.address) ?? 0), 0);
  const anyLoad = total > 0 || Object.keys(evaluation.load.resources).length > 0;
  for (const r of view.resources) {
    if (out.nodes[r.address]) continue;
    const rate = traffic.get(r.address) ?? 0;
    if (rate > 0 && total > 0) {
      const share = rate / total;
      const pct = share < 0.01 ? "<1%" : percent(share);
      out.nodes[r.address] = {
        bar: {
          value: share,
          label: `${pct} · ${count(rate)}/s`,
          share: true,
          title: `${pct} of the stack's traffic, ${count(rate)} per second at average load. No capacity figure, so no utilisation.`,
        },
      };
    } else if (anyLoad && !r.free && !evaluation.load.resources[r.address]) {
      out.nodes[r.address] = { note: "no traffic" };
    }
  }
  const loads = Object.values(evaluation.load.edges);
  const max = Math.max(1, ...loads.map((e) => e.ops_per_second));
  for (const e of loads) {
    const t = Math.log10(1 + e.ops_per_second) / Math.log10(1 + max);
    out.edges[e.edge_id] = { width: MIN_EDGE + (MAX_EDGE - MIN_EDGE) * t, label: e.label };
  }
  return out;
};
