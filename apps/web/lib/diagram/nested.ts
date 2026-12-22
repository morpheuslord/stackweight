/**
 * Network view layout: containment frames packed tightly, request flow running down.
 *
 * A layered layout over the whole hierarchy (ELK with hierarchy included) makes every layer
 * a band across the entire stack, so frames sprawl and small regions end up far apart. This
 * lays each frame out on its own instead, bottom up, with a few rules that read like a
 * hand-drawn architecture diagram:
 *
 * - every resource gets a rank: its longest distance from an entry point (users, a CDN);
 * - inside a frame with no sub-frames, resources sit in rows by rank;
 * - in a frame with sub-frames, resources that come before every sub-frame sit in a row
 *   above them, sub-frames whose ranks overlap sit side by side and later ones stack below,
 *   and the remaining resources (regional services, chips) stack in a column beside them;
 * - rows and frames are ordered by the barycentre of their neighbours, over a few passes,
 *   keeping the pass with the fewest crossings.
 *
 * Edges are then routed orthogonally around the resources (frames are not obstacles), with
 * edges from one resource leaving through one point so they share their first run.
 */
import type { Rect } from "./hull";
import {
  nodeSize,
  type EdgeRoutes,
  type FlowEdge,
  type FlowNode,
  type GroupKind,
  type Point,
} from "./types";

const PAD: Record<GroupKind, { t: number; l: number; r: number; b: number }> = {
  provider: { t: 28, l: 14, r: 14, b: 14 },
  region: { t: 28, l: 14, r: 14, b: 14 },
  network: { t: 28, l: 14, r: 14, b: 14 },
  zone: { t: 26, l: 12, r: 12, b: 12 },
  subnet: { t: 28, l: 10, r: 10, b: 10 },
};

/** Between rank rows: room for an edge's turn and its label. */
const ROW_GAP = 40;
/** Between neighbours in a row. */
const COL_GAP = 24;
/** Between frames side by side or stacked. */
const FRAME_GAP = 16;
/** Between the frames and a column of resources beside them. */
const SIDE_GAP = 36;
/** Between items stacked in a column. */
const STACK_GAP = 10;
/** Most resources in one row before it wraps. */
const ROW_MAX = 4;

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Tree {
  byId: Map<string, FlowNode>;
  children: Map<string | null, string[]>;
  order: Map<string, number>;
}

function buildTree(nodes: FlowNode[]): Tree {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const children = new Map<string | null, string[]>();
  const order = new Map<string, number>();
  nodes.forEach((n, i) => {
    order.set(n.id, i);
    const parent = n.parentId && byId.has(n.parentId) ? n.parentId : null;
    children.set(parent, [...(children.get(parent) ?? []), n.id]);
  });
  return { byId, children, order };
}

/**
 * Rank of every node: the longest path from a node with no incoming flow. Reference edges
 * (a CDN naming its firewall) do not add a rank: the target sits beside its source.
 * Nodes on no edge get no rank.
 */
export function ranks(nodes: FlowNode[], edges: FlowEdge[]): Map<string, number> {
  const ids = new Set(nodes.filter((n) => n.type !== "group").map((n) => n.id));
  const flow = edges.filter(
    (e) => ids.has(e.source) && ids.has(e.target) && e.data?.kind !== "reference",
  );
  const out = new Map<string, string[]>();
  const indeg = new Map<string, number>();
  const touched = new Set<string>();
  for (const e of flow) {
    out.set(e.source, [...(out.get(e.source) ?? []), e.target]);
    indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
    touched.add(e.source).add(e.target);
  }
  const rank = new Map<string, number>();
  const queue = [...touched].filter((id) => !indeg.get(id));
  for (const id of queue) rank.set(id, 0);
  const left = new Map(indeg);
  while (queue.length) {
    const id = queue.shift() as string;
    for (const t of out.get(id) ?? []) {
      rank.set(t, Math.max(rank.get(t) ?? 0, (rank.get(id) ?? 0) + 1));
      const n = (left.get(t) ?? 1) - 1;
      left.set(t, n);
      if (n === 0) queue.push(t);
    }
  }
  // Nodes on a cycle: one past the highest ranked node that feeds them.
  for (const id of touched) {
    if (rank.has(id)) continue;
    const feeders = flow.filter((e) => e.target === id && rank.has(e.source));
    rank.set(id, Math.max(0, ...feeders.map((e) => (rank.get(e.source) ?? 0) + 1)));
  }
  for (const e of edges) {
    if (e.data?.kind === "reference" && !rank.has(e.target) && rank.has(e.source))
      rank.set(e.target, rank.get(e.source) ?? 0);
  }
  return rank;
}

interface Item {
  id: string;
  /** Public subnets lead their zone: internet-facing parts sit above the private ones. */
  lead?: boolean;
  w: number;
  h: number;
  group: boolean;
  min?: number | undefined;
  max?: number | undefined;
  hint: number;
}

interface Placed {
  /** Positions relative to the parent's content origin, by child id. */
  rel: Map<string, Point>;
  w: number;
  h: number;
}

function packRow(items: Item[], y: number, width: number, rel: Map<string, Point>): number {
  const rowW = items.reduce((s, it) => s + it.w, 0) + COL_GAP * Math.max(0, items.length - 1);
  let x = Math.max(0, (width - rowW) / 2);
  let h = 0;
  for (const it of items) {
    rel.set(it.id, { x, y });
    x += it.w + COL_GAP;
    h = Math.max(h, it.h);
  }
  return h;
}

const rowWidth = (items: Item[]) =>
  items.reduce((s, it) => s + it.w, 0) + COL_GAP * Math.max(0, items.length - 1);

/** Resources in rows by rank; unranked ones join the first row; long rows wrap. */
function rowsByRank(items: Item[]): Placed {
  const byRank = new Map<number, Item[]>();
  const loose: Item[] = [];
  for (const it of items) {
    if (it.min === undefined) loose.push(it);
    else byRank.set(it.min, [...(byRank.get(it.min) ?? []), it]);
  }
  const rows: Item[][] = [...byRank.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([, r]) => r.sort((a, b) => a.hint - b.hint));
  if (loose.length) {
    const sorted = loose.sort((a, b) => a.hint - b.hint);
    if (rows[0] && rows[0].length + sorted.length <= ROW_MAX) rows[0].push(...sorted);
    else rows.push(sorted);
  }
  const wrapped = rows.flatMap((r) => {
    const out: Item[][] = [];
    for (let i = 0; i < r.length; i += ROW_MAX) out.push(r.slice(i, i + ROW_MAX));
    return out;
  });
  const width = Math.max(0, ...wrapped.map(rowWidth));
  const rel = new Map<string, Point>();
  let y = 0;
  wrapped.forEach((r, i) => {
    y += packRow(r, y, width, rel) + (i < wrapped.length - 1 ? ROW_GAP : 0);
  });
  return { rel, w: width, h: y };
}

/** A frame with sub-frames: a row above, bands of frames, a column of the rest beside them. */
function framesAndColumn(items: Item[], sideLeft: boolean): Placed {
  const groups = items.filter((i) => i.group);
  const leaves = items.filter((i) => !i.group);
  const gmin = Math.min(...groups.map((g) => g.min ?? Infinity));
  const top = leaves
    .filter((l) => l.min !== undefined && l.min <= gmin)
    .sort((a, b) => a.hint - b.hint);
  const later = leaves
    .filter((l) => l.min !== undefined && !top.includes(l))
    .sort((a, b) => (a.min ?? 99) - (b.min ?? 99) || a.hint - b.hint);
  // Unranked parts (alarms, chips) join the column beside the frames when there is one,
  // else the row above them, else a row below them; never a column of their own.
  const loose = leaves
    .filter((l) => l.min === undefined)
    .sort((a, b) => a.h - b.h || a.hint - b.hint);
  const side = later.length ? [...later, ...loose] : [];
  const bottom: Item[] = [];
  if (!later.length) {
    if (top.length && top.length + loose.length <= ROW_MAX) top.push(...loose);
    else bottom.push(...loose);
  }

  const sorted = [...groups].sort(
    (a, b) =>
      Number(Boolean(b.lead)) - Number(Boolean(a.lead)) ||
      (a.min ?? 99) - (b.min ?? 99) ||
      a.hint - b.hint,
  );
  const bands: Item[][] = [];
  for (const g of sorted) {
    const band = bands.at(-1);
    if (band?.[0]?.lead && !g.lead) {
      bands.push([g]);
      continue;
    }
    const bmin = band ? Math.min(...band.map((b) => b.min ?? 99)) : 0;
    const bmax = band ? Math.max(...band.map((b) => b.max ?? -1)) : 0;
    if (band && !(g.min !== undefined && g.min > bmin && g.min >= bmax)) band.push(g);
    else bands.push([g]);
  }
  bands.forEach((b) => b.sort((x, y) => x.hint - y.hint));
  const bandW = (b: Item[]) =>
    b.reduce((s, it) => s + it.w, 0) + FRAME_GAP * Math.max(0, b.length - 1);
  const coreW = Math.max(rowWidth(top), rowWidth(bottom), ...bands.map(bandW));

  const rel = new Map<string, Point>();
  let y = 0;
  if (top.length) y += packRow(top, 0, coreW, rel) + ROW_GAP - 8;
  const bandsTop = y;
  bands.forEach((b, i) => {
    let x = (coreW - bandW(b)) / 2;
    let h = 0;
    for (const g of b) {
      rel.set(g.id, { x, y });
      x += g.w + FRAME_GAP;
      h = Math.max(h, g.h);
    }
    y += h + (i < bands.length - 1 ? FRAME_GAP : 0);
  });
  if (bottom.length) {
    y += FRAME_GAP;
    let x = 0;
    let h = 0;
    for (const it of bottom) {
      rel.set(it.id, { x, y });
      x += it.w + COL_GAP;
      h = Math.max(h, it.h);
    }
    y += h;
  }
  const coreH = y;

  // The column beside the frames, wrapping into more columns past the frames' height.
  const columns: Item[][] = [];
  let colH = 0;
  for (const it of side) {
    const col = columns.at(-1);
    if (!col || (colH + it.h > Math.max(coreH - bandsTop, 120) && col.length)) {
      columns.push([it]);
      colH = it.h + STACK_GAP;
    } else {
      col.push(it);
      colH += it.h + STACK_GAP;
    }
  }
  const colWs = columns.map((c) => Math.max(...c.map((it) => it.w)));
  const sideW = colWs.reduce((s, w) => s + w + SIDE_GAP, 0);
  const shift = sideLeft ? sideW : 0;
  if (shift) for (const [id, p] of rel) rel.set(id, { x: p.x + shift, y: p.y });
  let cx = sideLeft ? 0 : coreW + SIDE_GAP;
  let maxH = coreH;
  columns.forEach((col, i) => {
    let cy = bandsTop;
    const w = colWs[i] ?? 0;
    for (const it of col) {
      rel.set(it.id, { x: cx, y: cy });
      cy += it.h + STACK_GAP;
    }
    maxH = Math.max(maxH, cy - STACK_GAP);
    cx += w + SIDE_GAP;
  });
  return { rel, w: coreW + sideW, h: maxH };
}

interface Pass {
  rel: Map<string, Point>;
  size: Map<string, { w: number; h: number }>;
}

function runPass(
  tree: Tree,
  rank: Map<string, number>,
  hints: Map<string, number>,
  rootSideLeft: boolean,
): Pass {
  const rel = new Map<string, Point>();
  const size = new Map<string, { w: number; h: number }>();
  const span = new Map<string, { min?: number; max?: number }>();

  const visit = (parent: string | null): void => {
    const kids = tree.children.get(parent) ?? [];
    const items: Item[] = [];
    for (const id of kids) {
      const n = tree.byId.get(id);
      if (!n) continue;
      if (n.type === "group") {
        visit(id);
        const s = size.get(id) ?? { w: 0, h: 0 };
        const sp = span.get(id) ?? {};
        const lead = n.data.kind === "subnet" && /\bpub/i.test(n.data.label);
        items.push({ id, w: s.w, h: s.h, group: true, lead, ...sp, hint: hints.get(id) ?? 0 });
      } else {
        const s = nodeSize(n);
        const r = rank.get(id);
        items.push({
          id,
          w: s.width,
          h: s.height,
          group: false,
          min: r,
          max: r,
          hint: hints.get(id) ?? 0,
        });
      }
    }
    const ranked = items.filter((i) => i.min !== undefined);
    const sp: { min?: number; max?: number } = ranked.length
      ? {
          min: Math.min(...ranked.map((i) => i.min ?? 0)),
          max: Math.max(...ranked.map((i) => i.max ?? 0)),
        }
      : {};
    const placed = items.some((i) => i.group)
      ? framesAndColumn(items, parent === null && rootSideLeft)
      : rowsByRank(items);
    const node = parent ? tree.byId.get(parent) : undefined;
    const pad = node?.type === "group" ? PAD[node.data.kind] : { t: 0, l: 0, r: 0, b: 0 };
    for (const [id, p] of placed.rel) rel.set(id, { x: p.x + pad.l, y: p.y + pad.t });
    if (parent) {
      size.set(parent, {
        w: Math.max(placed.w, 120) + pad.l + pad.r,
        h: Math.max(placed.h, 30) + pad.t + pad.b,
      });
      span.set(parent, sp);
    }
  };
  visit(null);
  return { rel, size };
}

function absolute(tree: Tree, pass: Pass): Map<string, Box> {
  const out = new Map<string, Box>();
  const walk = (parent: string | null, ox: number, oy: number) => {
    for (const id of tree.children.get(parent) ?? []) {
      const n = tree.byId.get(id);
      const p = pass.rel.get(id) ?? { x: 0, y: 0 };
      if (!n) continue;
      const s = n.type === "group" ? pass.size.get(id) : undefined;
      const sz = s ?? { w: nodeSize(n).width, h: nodeSize(n).height };
      const box = { x: ox + p.x, y: oy + p.y, w: sz.w, h: sz.h };
      out.set(id, box);
      if (n.type === "group") walk(id, box.x, box.y);
    }
  };
  walk(null, 0, 0);
  return out;
}

function crossings(edges: FlowEdge[], boxes: Map<string, Box>): number {
  const segs = edges
    .map((e) => {
      const a = boxes.get(e.source);
      const b = boxes.get(e.target);
      return a && b ? { s: e.source, t: e.target, a: centre(a), b: centre(b) } : null;
    })
    .filter((s): s is NonNullable<typeof s> => s !== null);
  let n = 0;
  for (let i = 0; i < segs.length; i++) {
    for (let j = i + 1; j < segs.length; j++) {
      const p = segs[i];
      const q = segs[j];
      if (!p || !q) continue;
      if (p.s === q.s || p.t === q.t || p.s === q.t || p.t === q.s) continue;
      if (intersects(p.a, p.b, q.a, q.b)) n += 1;
    }
  }
  return n;
}

const centre = (b: Box): Point => ({ x: b.x + b.w / 2, y: b.y + b.h / 2 });

function intersects(p1: Point, p2: Point, p3: Point, p4: Point): boolean {
  const d = (a: Point, b: Point, c: Point) => (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
  const d1 = d(p3, p4, p1);
  const d2 = d(p3, p4, p2);
  const d3 = d(p1, p2, p3);
  const d4 = d(p1, p2, p4);
  return d1 * d2 < 0 && d3 * d4 < 0;
}

/** Places root resources that are only fed (third-party services) level with their feeder. */
function alignRootSinks(
  tree: Tree,
  edges: FlowEdge[],
  boxes: Map<string, Box>,
  rel: Map<string, Point>,
  rank: Map<string, number>,
) {
  const roots = tree.children.get(null) ?? [];
  const groupsTop = Math.min(
    ...roots.filter((id) => tree.byId.get(id)?.type === "group").map((id) => boxes.get(id)?.y ?? 0),
  );
  const taken: Box[] = [];
  for (const id of roots) {
    const n = tree.byId.get(id);
    if (!n || n.type === "group") continue;
    const b = boxes.get(id);
    if (!b || b.y < groupsTop || !rank.has(id)) continue;
    const feeders = edges
      .filter((e) => e.target === id)
      .map((e) => boxes.get(e.source))
      .filter((f): f is Box => Boolean(f));
    if (!feeders.length) continue;
    let y = feeders.reduce((s, f) => s + f.y + f.h / 2, 0) / feeders.length - b.h / 2;
    for (const t of taken)
      if (Math.abs(t.x - b.x) < 1 && y < t.y + t.h + STACK_GAP) y = t.y + t.h + STACK_GAP;
    const dy = y - b.y;
    const p = rel.get(id);
    if (p) rel.set(id, { x: p.x, y: p.y + dy });
    b.y = y;
    taken.push(b);
  }
}

export interface NestedLayout {
  nodes: FlowNode[];
  routes: EdgeRoutes;
}

/** Lays out the Network view: nested frames, rows by rank, orthogonal routes. */
export function nestedLayout(nodes: FlowNode[], edges: FlowEdge[]): NestedLayout {
  const tree = buildTree(nodes);
  const rank = ranks(nodes, edges);
  const live = edges.filter((e) => tree.byId.has(e.source) && tree.byId.has(e.target));

  let hints = new Map<string, number>();
  for (const [id, i] of tree.order) hints.set(id, i);
  const rootSideLeft = (tree.children.get(null) ?? []).some((id) => {
    const n = tree.byId.get(id);
    return n?.type === "external";
  });
  let best: { pass: Pass; boxes: Map<string, Box>; score: number } | null = null;
  for (let i = 0; i < 4; i++) {
    const pass = runPass(tree, rank, hints, rootSideLeft);
    const boxes = absolute(tree, pass);
    const score = crossings(live, boxes);
    if (!best || score < best.score) best = { pass, boxes, score };
    hints = barycentres(tree, live, boxes);
  }
  if (!best) return { nodes, routes: {} };
  alignRootSinks(tree, live, best.boxes, best.pass.rel, rank);

  const laid = nodes.map((n): FlowNode => {
    const p = best.pass.rel.get(n.id) ?? { x: 0, y: 0 };
    if (n.type === "group") {
      const s = best.pass.size.get(n.id) ?? { w: 0, h: 0 };
      return { ...n, position: p, width: s.w, height: s.h, style: { width: s.w, height: s.h } };
    }
    return { ...n, position: p };
  });
  const rects = new Map<string, Rect>();
  for (const [id, b] of best.boxes) {
    if (tree.byId.get(id)?.type !== "group")
      rects.set(id, { x: b.x, y: b.y, width: b.w, height: b.h });
  }
  return { nodes: laid, routes: routeEdges(live, rects, rank) };
}

function barycentres(tree: Tree, edges: FlowEdge[], boxes: Map<string, Box>): Map<string, number> {
  const out = new Map<string, number>();
  const cx = (id: string) => {
    const b = boxes.get(id);
    return b ? b.x + b.w / 2 : 0;
  };
  const leafHint = new Map<string, number>();
  for (const [id, n] of tree.byId) {
    if (n.type === "group") continue;
    const preds = edges.filter((e) => e.target === id).map((e) => cx(e.source));
    const succs = edges.filter((e) => e.source === id).map((e) => cx(e.target));
    const pool = preds.length ? preds : succs;
    const mean = pool.length ? pool.reduce((s, v) => s + v, 0) / pool.length : cx(id);
    // Lean on the neighbours but keep some of the current place, so passes settle.
    leafHint.set(id, 0.7 * mean + 0.3 * cx(id));
  }
  const groupHint = (id: string): number => {
    const kids = tree.children.get(id) ?? [];
    const vals = kids.map((k) =>
      tree.byId.get(k)?.type === "group" ? groupHint(k) : (leafHint.get(k) ?? cx(k)),
    );
    const v = vals.length ? vals.reduce((s, x) => s + x, 0) / vals.length : cx(id);
    out.set(id, v);
    return v;
  };
  for (const id of tree.children.get(null) ?? []) {
    if (tree.byId.get(id)?.type === "group") groupHint(id);
  }
  for (const [id, v] of leafHint) out.set(id, v);
  return out;
}

/* ---------- Orthogonal edge routing ---------- */

type Side = "top" | "bottom" | "left" | "right";

const INFLATE = 5;

function hitsRect(a: Point, b: Point, r: Rect): boolean {
  const x0 = Math.min(a.x, b.x);
  const x1 = Math.max(a.x, b.x);
  const y0 = Math.min(a.y, b.y);
  const y1 = Math.max(a.y, b.y);
  return (
    x1 > r.x - INFLATE &&
    x0 < r.x + r.width + INFLATE &&
    y1 > r.y - INFLATE &&
    y0 < r.y + r.height + INFLATE
  );
}

function pathHits(pts: Point[], obstacles: Rect[]): number {
  let n = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i] as Point;
    const b = pts[i + 1] as Point;
    for (const r of obstacles) if (hitsRect(a, b, r)) n += 1;
  }
  return n;
}

function pathLength(pts: Point[]): number {
  let s = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i] as Point;
    const b = pts[i + 1] as Point;
    s += Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
  }
  return s;
}

/** Drops repeated and collinear points. */
export function simplify(pts: Point[]): Point[] {
  const out: Point[] = [];
  for (const p of pts) {
    const last = out.at(-1);
    if (last && Math.abs(last.x - p.x) < 0.5 && Math.abs(last.y - p.y) < 0.5) continue;
    const prev = out.at(-2);
    if (
      prev &&
      last &&
      ((Math.abs(prev.x - last.x) < 0.5 && Math.abs(last.x - p.x) < 0.5) ||
        (Math.abs(prev.y - last.y) < 0.5 && Math.abs(last.y - p.y) < 0.5))
    )
      out.pop();
    out.push(p);
  }
  return out;
}

interface Seg {
  a: Point;
  b: Point;
  source: string;
  target: string;
}

/**
 * What a path costs against the edges already drawn: crossings, and runs on top of an edge
 * from elsewhere. Running along an edge that shares this one's source or target is a bundle,
 * which is wanted, so it earns a little back.
 */
function conflicts(pts: Point[], drawn: Seg[], source: string, target: string): number {
  let cost = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i] as Point;
    const b = pts[i + 1] as Point;
    const horizontal = Math.abs(a.y - b.y) < 0.5;
    for (const s of drawn) {
      const kin = s.source === source || s.target === target;
      const sh = Math.abs(s.a.y - s.b.y) < 0.5;
      if (horizontal === sh) {
        const gap = horizontal ? Math.abs(a.y - s.a.y) : Math.abs(a.x - s.a.x);
        if (gap >= 6) continue;
        const [p0, p1] = horizontal ? [a.x, b.x] : [a.y, b.y];
        const [q0, q1] = horizontal ? [s.a.x, s.b.x] : [s.a.y, s.b.y];
        const overlap =
          Math.min(Math.max(p0, p1), Math.max(q0, q1)) -
          Math.max(Math.min(p0, p1), Math.min(q0, q1));
        if (overlap <= 2) continue;
        if (kin) cost -= gap < 0.5 ? overlap * 0.5 : 0;
        else cost += 60 + overlap * 2;
      } else if (!kin) {
        const h = horizontal ? { a, b } : s;
        const v = horizontal ? s : { a, b };
        const hx0 = Math.min(h.a.x, h.b.x);
        const hx1 = Math.max(h.a.x, h.b.x);
        const vy0 = Math.min(v.a.y, v.b.y);
        const vy1 = Math.max(v.a.y, v.b.y);
        if (v.a.x > hx0 + 1 && v.a.x < hx1 - 1 && h.a.y > vy0 + 1 && h.a.y < vy1 - 1) cost += 40;
      }
    }
  }
  return cost;
}

/** The sides an edge would naturally use: down the flow, or across to a neighbour. */
function naturalSides(s: Rect, t: Rect): { out: Side; in: Side } {
  const below = t.y >= s.y + s.height + 6;
  const above = t.y + t.height <= s.y - 6;
  const right = t.x >= s.x + s.width + 12;
  const left = t.x + t.width <= s.x - 12;
  if (below) return { out: "bottom", in: "top" };
  if (above && !right && !left) return { out: "top", in: "bottom" };
  if (right) return { out: "right", in: "left" };
  if (left) return { out: "left", in: "right" };
  return { out: "bottom", in: "top" };
}

/** True when side `side` of `r` faces away from `other` (sign -1) by more than a margin. */
function faces(r: Rect, side: Side, other: Rect, sign: 1 | -1): boolean {
  const c = { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  const o = { x: other.x + other.width / 2, y: other.y + other.height / 2 };
  const n = NORMAL_OF[side];
  const dot = (o.x - c.x) * n.x + (o.y - c.y) * n.y;
  return sign < 0 ? dot < -40 : dot > 40;
}

const NORMAL_OF: Record<Side, Point> = {
  top: { x: 0, y: -1 },
  bottom: { x: 0, y: 1 },
  left: { x: -1, y: 0 },
  right: { x: 1, y: 0 },
};

const NORMAL: Record<Side, Point> = {
  top: { x: 0, y: -1 },
  bottom: { x: 0, y: 1 },
  left: { x: -1, y: 0 },
  right: { x: 1, y: 0 },
};
const SIDES: Side[] = ["bottom", "top", "right", "left"];
const STUB = 16;

function anchor(r: Rect, side: Side, t = 0.5): Point {
  switch (side) {
    case "top":
      return { x: r.x + r.width * t, y: r.y };
    case "bottom":
      return { x: r.x + r.width * t, y: r.y + r.height };
    case "left":
      return { x: r.x, y: r.y + r.height * t };
    default:
      return { x: r.x + r.width, y: r.y + r.height * t };
  }
}

/** Every orthogonal path from one side of s to one side of t worth scoring. */
function candidatePaths(
  start: Point,
  out: Side,
  end: Point,
  inn: Side,
  rails: { xs: number[]; ys: number[] },
): Point[][] {
  const a = { x: start.x + NORMAL[out].x * STUB, y: start.y + NORMAL[out].y * STUB };
  const b = { x: end.x + NORMAL[inn].x * STUB, y: end.y + NORMAL[inn].y * STUB };
  const mids: Point[][] = [[{ x: a.x, y: b.y }], [{ x: b.x, y: a.y }]];
  const ys = [(a.y + b.y) / 2, a.y, b.y, ...rails.ys];
  const xs = [(a.x + b.x) / 2, a.x, b.x, ...rails.xs];
  for (const y of ys)
    mids.push([
      { x: a.x, y },
      { x: b.x, y },
    ]);
  for (const x of xs)
    mids.push([
      { x, y: a.y },
      { x, y: b.y },
    ]);
  return mids.map((m) => [start, a, ...m, b, end]);
}

interface Scored {
  pts: Point[];
  score: number;
}

/**
 * A path's cost: running through a resource is all but ruled out, then come crossings and
 * shared runs with other edges, then length and turns. Gives up (Infinity) as soon as the
 * cost passes `bound`, the best found so far, which keeps the search quick.
 */
function score(
  raw: Point[],
  pts: Point[],
  obstacles: Rect[],
  ends: Rect[],
  drawn: Seg[],
  edge: FlowEdge,
  base: number,
  bound: number,
): number {
  let cost = base + pathLength(pts) + (pts.length - 2) * 14;
  if (cost >= bound) return Infinity;
  // The stubs leave the end nodes; the rest may not run back through them.
  cost += (pathHits(pts, obstacles) + pathHits(raw.slice(1, -1), ends)) * 10_000;
  if (cost >= bound) return Infinity;
  return cost + conflicts(pts, drawn, edge.source, edge.target);
}

/** Orthogonal routes for every edge, avoiding resources, with shared exits per source. */
export function routeEdges(
  edges: FlowEdge[],
  rects: Map<string, Rect>,
  rank: Map<string, number> = new Map(),
): EdgeRoutes {
  const all = [...rects.entries()];
  // Channels just outside the resources near the edge: where a route can turn or pass.
  const railsFor = (obstacles: Rect[], s: Rect, t: Rect) => {
    const x0 = Math.min(s.x, t.x) - 80;
    const x1 = Math.max(s.x + s.width, t.x + t.width) + 80;
    const y0 = Math.min(s.y, t.y) - 80;
    const y1 = Math.max(s.y + s.height, t.y + t.height) + 80;
    const near = obstacles.filter(
      (r) => r.x + r.width > x0 && r.x < x1 && r.y + r.height > y0 && r.y < y1,
    );
    const uniq = (v: number[]) => [...new Set(v.map((n) => Math.round(n)))];
    return {
      xs: uniq(near.flatMap((r) => [r.x - 12, r.x + r.width + 12])),
      ys: uniq(near.flatMap((r) => [r.y - 12, r.y + r.height + 12])),
    };
  };
  const plan = edges
    .map((e) => {
      const s = rects.get(e.source);
      const t = rects.get(e.target);
      if (!s || !t) return null;
      const obstacles = all.filter(([id]) => id !== e.source && id !== e.target).map(([, r]) => r);
      return { e, s, t, obstacles, rails: railsFor(obstacles, s, t), natural: naturalSides(s, t) };
    })
    .filter((p): p is NonNullable<typeof p> => p !== null);
  // In flow order, short edges first: the main flow gets the straight runs, and the long
  // edges to the side column find their way around it.
  const len = (p: (typeof plan)[number]) => Math.abs(p.t.y - p.s.y) + Math.abs(p.t.x - p.s.x);
  plan.sort(
    (a, b) => (rank.get(a.e.source) ?? 99) - (rank.get(b.e.source) ?? 99) || len(a) - len(b),
  );

  type Choice = { out: Side; in: Side; at: number };
  // Where an edge may leave a side: its middle, or level with a channel between neighbours.
  const exits = (p: (typeof plan)[number], side: Side): number[] => {
    const vertical = side === "top" || side === "bottom";
    const lo = vertical ? p.s.x : p.s.y;
    const len = vertical ? p.s.width : p.s.height;
    const rails = vertical ? p.rails.xs : p.rails.ys;
    const ts = rails
      .map((v) => (v - lo) / len)
      .filter((t) => t > 0.12 && t < 0.88)
      .slice(0, 6);
    return [0.5, ...ts];
  };
  const route = (
    p: (typeof plan)[number],
    drawn: Seg[],
    choices: Choice[],
    entry: number,
  ): (Scored & Choice) | null => {
    let best: (Scored & Choice) | null = null;
    for (const ch of choices) {
      const start = anchor(p.s, ch.out, ch.at);
      const end = anchor(p.t, ch.in, entry);
      const base =
        Math.abs(ch.at - 0.5) * 20 +
        (ch.out === p.natural.out ? 0 : 80) +
        (ch.in === p.natural.in ? 0 : 80);
      for (const c of candidatePaths(start, ch.out, end, ch.in, p.rails)) {
        const pts = simplify(c);
        const sc = score(
          c,
          pts,
          p.obstacles,
          [p.s, p.t],
          drawn,
          p.e,
          base,
          best?.score ?? Infinity,
        );
        if (sc < (best?.score ?? Infinity)) best = { pts, score: sc, ...ch };
      }
    }
    return best;
  };

  // First pass: pick the sides and exits with centred entries. Edges leaving one node
  // keep the exit the first of them took, so they leave as one bundle.
  const chosen = new Map<string, Choice>();
  const exitOf = new Map<string, Choice>();
  const drawn1: Seg[] = [];
  for (const p of plan) {
    const outs = SIDES.filter((o) => o === p.natural.out || !faces(p.s, o, p.t, -1));
    const ins = SIDES.filter((i) => i === p.natural.in || !faces(p.t, i, p.s, -1));
    const choices: Choice[] = outs.flatMap((o) => {
      const prior = exitOf.get(`${p.e.source}|${o}`);
      const ats = prior ? [prior.at] : o === p.natural.out ? exits(p, o) : [0.5];
      return ins.flatMap((i) => ats.map((at) => ({ out: o, in: i, at })));
    });
    const r = route(p, drawn1, choices, 0.5);
    if (!r) continue;
    const choice = { out: r.out, in: r.in, at: r.at };
    chosen.set(p.e.id, choice);
    exitOf.set(`${p.e.source}|${r.out}`, choice);
    for (let i = 0; i < r.pts.length - 1; i++)
      drawn1.push({
        a: r.pts[i] as Point,
        b: r.pts[i + 1] as Point,
        source: p.e.source,
        target: p.e.target,
      });
  }

  // Spread several edges arriving on one side of a node along that side, in source order.
  const arrivals = new Map<string, (typeof plan)[number][]>();
  for (const p of plan) {
    const c = chosen.get(p.e.id);
    if (!c) continue;
    const key = `${p.e.target}|${c.in}`;
    arrivals.set(key, [...(arrivals.get(key) ?? []), p]);
  }
  const entryAt = new Map<string, number>();
  for (const [key, list] of arrivals) {
    const side = key.split("|").at(-1);
    const vertical = side === "top" || side === "bottom";
    list.sort((a, b) =>
      vertical
        ? a.s.x + a.s.width / 2 - (b.s.x + b.s.width / 2)
        : a.s.y + a.s.height / 2 - (b.s.y + b.s.height / 2),
    );
    // A few arrivals spread along the side; more meet in the middle as one bundle.
    const spread = list.length <= 3;
    list.forEach((p, i) => entryAt.set(p.e.id, spread ? (i + 1) / (list.length + 1) : 0.5));
  }

  // Second pass: route again on those sides with the spread entries.
  const drawn: Seg[] = [];
  const routes: EdgeRoutes = {};
  for (const p of plan) {
    const c = chosen.get(p.e.id);
    if (!c) continue;
    const r = route(p, drawn, [c], entryAt.get(p.e.id) ?? 0.5);
    if (!r) continue;
    routes[p.e.id] = r.pts;
    for (let i = 0; i < r.pts.length - 1; i++)
      drawn.push({
        a: r.pts[i] as Point,
        b: r.pts[i + 1] as Point,
        source: p.e.source,
        target: p.e.target,
      });
  }
  return routes;
}
