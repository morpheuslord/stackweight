import { money } from "../format";
import type { Lens, LensStyles } from "./types";

export const COST_EDGE_COLOR = "var(--src-hidden)";

/** Cost: node bar by share of the largest cost, billable edges coloured with their monthly cost. */
export const costLens: Lens = (evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const costs = Object.entries(evaluation.estimate.resources).filter(([, c]) => c.monthly > 0);
  const max = Math.max(1, ...costs.map(([, c]) => c.monthly));
  for (const [address, c] of costs) {
    out.nodes[address] = {
      bar: { value: c.monthly / max, label: money(c.monthly) },
      label: money(c.monthly),
    };
  }
  for (const edge of view.edges) {
    if (!edge.billable) continue;
    const monthly = evaluation.load.edges[edge.id]?.monthly_cost ?? null;
    out.edges[edge.id] = {
      color: COST_EDGE_COLOR,
      dashed: edge.crosses_zone,
      ...(monthly !== null ? { label: `${money(monthly)}/mo` } : {}),
    };
  }
  return out;
};
