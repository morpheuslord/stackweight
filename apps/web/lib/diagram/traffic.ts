import { INTERNET } from "../api/load-adapter";
import type { GraphEdge, GraphView, LoadResult } from "../api/types";

/**
 * The graph view with the traffic the load definitions send along it. The code alone rarely
 * says that an API reads a database hosted elsewhere, or that a CDN sits before a balancer;
 * the definitions do, so those paths are drawn too, and clients get a node of their own.
 */
export function withTraffic(view: GraphView, load: LoadResult): GraphView {
  const known = new Set(view.resources.map((r) => r.address));
  for (const x of view.externals) known.add(x.id);
  const drawn = new Set(view.edges.map((e) => e.id));
  const zone = new Map(view.resources.map((r) => [r.address, r.placement.zone.value]));
  const added: GraphEdge[] = [];
  let clients = false;
  for (const e of Object.values(load.edges)) {
    const entry = e.from === INTERNET && !known.has(INTERNET);
    if (drawn.has(e.edge_id) || e.from === e.to || !known.has(e.to)) continue;
    // A view that names its own clients already draws how they come in.
    if (entry ? view.externals.length > 0 : !known.has(e.from)) continue;
    clients ||= entry;
    const a = zone.get(e.from);
    const b = zone.get(e.to);
    added.push({
      id: e.edge_id,
      from: e.from,
      to: e.to,
      kind: "data_flow",
      attribute: e.operation || null,
      billable: null,
      crosses_zone: typeof a === "string" && typeof b === "string" && a !== b,
    });
  }
  if (!added.length) return view;
  return {
    ...view,
    edges: [...view.edges, ...added],
    externals: clients
      ? [...view.externals, { id: INTERNET, label: "clients", kind: "actor" }]
      : view.externals,
  };
}
