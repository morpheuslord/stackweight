import type { GraphResource, GraphView } from "../api/types";
import { serviceTag } from "./tag";
import type { ChipNode, FlowEdge, FlowNode, GroupKind, GroupNode, NodeSize } from "./types";

const KINDS: GroupKind[] = ["provider", "region", "network", "zone", "subnet"];

const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null);

/** Group path of a resource: provider, then region, network, zone and subnet while each is known. */
export function groupPath(r: GraphResource): { id: string; kind: GroupKind; key: string }[] {
  const keys = [
    r.provider,
    // Platforms without regions say "global", which is not a place worth a frame.
    r.placement.region.value === "global" ? null : str(r.placement.region.value),
    str(r.placement.network_id.value),
    str(r.placement.zone.value),
    str(r.placement.subnet_id.value),
  ];
  const path: { id: string; kind: GroupKind; key: string }[] = [];
  let id = "g:";
  for (const [i, key] of keys.entries()) {
    if (!key) break;
    id = i === 0 ? `g:${key}` : `${id}/${key}`;
    path.push({ id, kind: KINDS[i] as GroupKind, key });
  }
  return path;
}

/** Tags drawn as one-line parts: they carry no load of their own. */
const COMPACT_TAGS = new Set(["ALARM", "EIP", "IGW", "R53", "VPCE", "SNS", "DNS"]);
/** Tags drawn larger, with their address: the data stores that usually break first. */
const LARGE_TAGS = new Set([
  "RDS",
  "SQL",
  "DDB",
  "CACHE",
  "MSK",
  "SUPA",
  "NEON",
  "MDB",
  "REDIS",
  "SNOW",
]);

/** How much room a resource takes on the diagram. */
export function sizeOf(r: GraphResource): NodeSize {
  const tag = serviceTag(r.type);
  if (r.free || COMPACT_TAGS.has(tag)) return "compact";
  if (LARGE_TAGS.has(tag)) return "large";
  return "standard";
}

export interface ToFlowOptions {
  /** Draw containment frames (Network view). Without them (Flow view) nodes sit on the root. */
  containment?: boolean;
  /** Free-type chips to show expanded, by chip id ("free:<groupId>"). */
  expandedFree?: Set<string>;
  /** Addresses of the parts that scale: they get a row for their rack. */
  scaling?: ReadonlySet<string>;
  /** Monthly cost per address, summed into collapsed chips. */
  costs?: Record<string, number>;
}

/**
 * Turns a graph view into React Flow nodes and edges. Group nodes nest by parentId.
 * A collapsed group renders as a chip with its member count and summed cost; free types
 * sit in a chip per group until that chip is expanded.
 */
export function toFlow(
  view: GraphView,
  collapsed: Set<string>,
  opts: ToFlowOptions = {},
): { nodes: FlowNode[]; edges: FlowEdge[] } {
  const containment = opts.containment ?? true;
  const groups = new Map<string, GroupNode>();
  const members = new Map<string, string[]>();
  const parentOf = new Map<string, string | undefined>();

  for (const r of view.resources) {
    const path = containment ? groupPath(r) : [];
    path.forEach((g, depth) => {
      if (!groups.has(g.id)) {
        const parentId = depth > 0 ? path[depth - 1]?.id : undefined;
        groups.set(g.id, {
          id: g.id,
          type: "group",
          position: { x: 0, y: 0 },
          ...(parentId ? { parentId } : {}),
          data: {
            kind: g.kind,
            label: view.labels[g.key] ?? g.key,
            key: g.key,
            depth,
            memberCount: 0,
          },
        });
      }
      members.set(g.id, [...(members.get(g.id) ?? []), r.address]);
    });
    parentOf.set(r.address, path.at(-1)?.id);
  }
  for (const [id, list] of members) {
    const g = groups.get(id);
    if (g) g.data.memberCount = list.length;
  }

  // Topmost collapsed ancestor hides everything below it.
  const hiddenBy = new Map<string, string>();
  const isHidden = (groupId: string | undefined): string | null => {
    let cur = groupId;
    let top: string | null = null;
    while (cur) {
      if (collapsed.has(cur)) top = cur;
      cur = groups.get(cur)?.parentId;
    }
    return top;
  };

  const nodes: FlowNode[] = [];
  const chips = new Map<string, ChipNode>();
  const addChip = (
    id: string,
    kind: "free" | "collapsed",
    label: string,
    groupId: string,
    parentId: string | undefined,
  ): ChipNode => {
    let chip = chips.get(id);
    if (!chip) {
      chip = {
        id,
        type: "chip",
        position: { x: 0, y: 0 },
        ...(parentId ? { parentId } : {}),
        data: { kind, label, count: 0, monthly: 0, groupId, members: [] },
      };
      chips.set(id, chip);
    }
    return chip;
  };

  const sortedGroups = [...groups.values()].sort(
    (a, b) => a.data.depth - b.data.depth || a.id.localeCompare(b.id),
  );
  for (const g of sortedGroups) {
    const top = isHidden(g.id);
    if (top === g.id) {
      const top2 = isHidden(g.parentId);
      if (!top2) addChip(`collapsed:${g.id}`, "collapsed", g.data.label, g.id, g.parentId);
      continue;
    }
    if (!top) nodes.push(g);
  }

  for (const ext of view.externals) {
    nodes.push({ id: ext.id, type: "external", position: { x: 0, y: 0 }, data: { external: ext } });
  }

  for (const r of view.resources) {
    const groupId = parentOf.get(r.address);
    const top = isHidden(groupId);
    if (top) {
      const chip = addChip(
        `collapsed:${top}`,
        "collapsed",
        groups.get(top)?.data.label ?? top,
        top,
        groups.get(top)?.parentId,
      );
      chip.data.count += 1;
      chip.data.monthly += opts.costs?.[r.address] ?? 0;
      chip.data.members.push(r.address);
      if (opts.scaling?.has(r.address)) chip.data.rack = true;
      hiddenBy.set(r.address, chip.id);
      continue;
    }
    if (r.free && !opts.scaling?.has(r.address)) {
      const chipId = `free:${groupId ?? "*"}`;
      if (!opts.expandedFree?.has(chipId)) {
        const chip = addChip(chipId, "free", "free resources", groupId ?? "*", groupId);
        chip.data.count += 1;
        chip.data.members.push(r.address);
        hiddenBy.set(r.address, chip.id);
        continue;
      }
    }
    nodes.push({
      id: r.address,
      type: r.derived ? "derived" : "resource",
      position: { x: 0, y: 0 },
      ...(groupId ? { parentId: groupId } : {}),
      data: opts.scaling?.has(r.address)
        ? { resource: r, size: sizeOf(r) === "large" ? "large" : "standard", rack: true }
        : { resource: r, size: sizeOf(r) },
    });
  }
  nodes.push(...chips.values());

  const edges = new Map<string, FlowEdge>();
  for (const e of view.edges) {
    const source = hiddenBy.get(e.from) ?? e.from;
    const target = hiddenBy.get(e.to) ?? e.to;
    if (source === target) continue;
    const id = `${source}->${target}`;
    const existing = edges.get(id);
    if (existing?.data) {
      existing.data.graphEdgeIds.push(e.id);
      existing.data.crossesZone ||= e.crosses_zone;
      continue;
    }
    edges.set(id, {
      id,
      source,
      target,
      type: "load",
      data: { graphEdgeIds: [e.id], crossesZone: e.crosses_zone, kind: e.kind },
    });
  }
  return { nodes, edges: [...edges.values()] };
}
