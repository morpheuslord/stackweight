import { percent } from "../format";
import { nodeSize, type FlowNode } from "./types";

export interface PresentOptions {
  /** The selected node's id, if any. */
  selected: string | null;
  /** Node types the person can select and focus. */
  selectable: Set<string | undefined>;
  /** Peak utilisation per address (0 to 1, null when no capacity is known). */
  utilisation: (id: string) => number | null | undefined;
  /** Monthly cost per address, summed into collapsed chips. */
  costs: Record<string, number>;
}

/**
 * Turns laid-out nodes into the nodes React Flow draws for the current estimate: selection,
 * focus, an accessible name with the load at peak, and each collapsed chip's summed cost.
 *
 * Every node that is not a frame carries its known size as `measured`. React Flow hides a
 * node it has no size for until its resize observer reports one, and it takes the size from
 * the node object it is given; the estimate changes these objects on every edit, and without
 * a size each edit hid every resource until the view was switched. Frames carry their laid
 * out width and height already.
 */
export function presentNodes(laid: FlowNode[], opts: PresentOptions): FlowNode[] {
  return laid.map((n): FlowNode => {
    const selectable = opts.selectable.has(n.type);
    const u = opts.utilisation(n.id);
    const label =
      n.type === "resource" || n.type === "derived"
        ? n.data.resource.label
        : n.type === "external"
          ? n.data.external.label
          : undefined;
    const base = {
      selected: n.id === opts.selected,
      selectable,
      focusable: selectable,
      draggable: false,
      ...(label
        ? { ariaLabel: `${label}${u !== undefined && u !== null ? `, ${percent(u)} at peak` : ""}` }
        : {}),
    };
    if (n.type === "group") return { ...n, ...base };
    const measured = n.measured?.width && n.measured.height ? n.measured : nodeSize(n);
    if (n.type === "chip" && n.data.kind === "collapsed") {
      const monthly = n.data.members.reduce((s, a) => s + (opts.costs[a] ?? 0), 0);
      return { ...n, ...base, measured, data: { ...n.data, monthly } };
    }
    return { ...n, ...base, measured };
  });
}
