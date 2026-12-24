import { money } from "../format";
import type { Lens, LensStyles } from "./types";

export const COST_EDGE_COLOR = "var(--src-hidden)";

const NOTE: Record<string, string> = {
  usage_not_provided: "usage not provided",
  price_not_found: "no price found",
  no_cost_model: "no cost model",
  not_published: "price not published",
};

/**
 * Cost: each node's monthly figure and its share of the largest; a node not fully priced is
 * marked partial (a figure with a part missing) or unknown (no figure). Billable transfer
 * edges are dashed in the warning colour with their monthly cost.
 */
export const costLens: Lens = (evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const all = Object.entries(evaluation.estimate.resources);
  const max = Math.max(1, ...all.map(([, c]) => c.monthly));
  for (const [address, c] of all) {
    if (c.state === "free" || c.state === "excluded") continue;
    const note = c.reason ? (NOTE[c.reason] ?? c.reason.replaceAll("_", " ")) : undefined;
    const unknown = c.state === "unpriced" && c.monthly <= 0;
    const partial = !unknown && (c.state === "unpriced" || c.reason !== null);
    out.nodes[address] = {
      cost: {
        monthly: c.monthly,
        share: c.monthly / max,
        state: unknown ? "unknown" : partial ? "partial" : "priced",
        ...(note ? { note } : {}),
      },
      ...(c.monthly > 0
        ? { bar: { value: c.monthly / max, label: money(c.monthly) }, label: money(c.monthly) }
        : {}),
    };
  }
  for (const edge of view.edges) {
    if (!edge.billable) continue;
    const monthly = evaluation.load.edges[edge.id]?.monthly_cost ?? null;
    out.edges[edge.id] = {
      color: COST_EDGE_COLOR,
      dashed: true,
      ...(monthly !== null ? { label: `${money(monthly)}/mo` } : {}),
    };
  }
  return out;
};
