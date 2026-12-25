import type { HistoryRow } from "../api/types";

/**
 * The lines beside the scan list, worked out row by row so every row can draw its own part:
 * nothing is measured, and a row can grow with its text.
 *
 * `main` sits in lane 0. Every other branch gets the first lane that is free between its
 * newest row (or the merge that ends it) and the scan it started from.
 */
export interface RailRow {
  lane: number;
  /** Lanes whose line runs through the whole row. */
  through: number[];
  /** The row's own line goes on above or below its dot. */
  up: boolean;
  down: boolean;
  /** Lanes of branches that start at this scan: they bend into its dot from above. */
  forks: number[];
  /** Lanes of branches merged by this scan: they bend out of its dot downwards. */
  merges: number[];
  kind: "scan" | "merge" | "event";
}

export interface Rail {
  rows: RailRow[];
  lanes: number;
}

export function railOf(rows: HistoryRow[], mainBranch = "main"): Rail {
  const at = new Map<string, number>();
  rows.forEach((r, i) => {
    if (r.kind === "scan") at.set(r.scan.id, i);
  });
  const end = rows.length;
  const below = (id: string): number => at.get(id) ?? end;

  // Where each branch's line starts and stops.
  const spans = new Map<string, { from: number; to: number }>();
  const widen = (branch: string, from: number, to: number) => {
    const s = spans.get(branch);
    spans.set(branch, s ? { from: Math.min(s.from, from), to: Math.max(s.to, to) } : { from, to });
  };
  rows.forEach((r, i) => {
    if (r.kind !== "scan") return;
    const first = r.scan.parents[0];
    widen(r.scan.branch, i, first ? below(first) : i);
    for (const p of r.scan.parents.slice(1)) {
      const target = rows[below(p)];
      if (target?.kind === "scan") widen(target.scan.branch, i, below(p));
    }
  });

  const lanes = new Map<string, number>([[mainBranch, 0]]);
  const busyUntil: number[] = [end];
  for (const [branch, s] of [...spans].sort((a, b) => a[1].from - b[1].from)) {
    if (branch === mainBranch) continue;
    let lane = busyUntil.findIndex((until, l) => l > 0 && until <= s.from);
    if (lane < 0) lane = busyUntil.length;
    busyUntil[lane] = s.to;
    lanes.set(branch, lane);
  }
  const laneOf = (branch: string): number => lanes.get(branch) ?? 0;

  const out: RailRow[] = rows.map((r) => ({
    lane: r.kind === "scan" ? laneOf(r.scan.branch) : 0,
    through: [],
    up: false,
    down: false,
    forks: [],
    merges: [],
    kind: r.kind !== "scan" ? "event" : r.scan.parents.length > 1 ? "merge" : "scan",
  }));
  const run = (lane: number, from: number, to: number) => {
    for (let i = from; i < Math.min(to, end); i++) {
      const row = out[i];
      if (!row) continue;
      if (row.lane === lane && row.kind === "event") {
        row.up = true;
        row.down = true;
      } else if (!row.through.includes(lane)) row.through.push(lane);
    }
  };

  rows.forEach((r, i) => {
    const row = out[i];
    if (r.kind !== "scan" || !row) return;
    r.scan.parents.forEach((id, nth) => {
      const j = below(id);
      const target = rows[j];
      const targetLane = target?.kind === "scan" ? laneOf(target.scan.branch) : null;
      if (nth === 0) {
        row.down = true;
        run(row.lane, i + 1, j);
        const parent = out[j];
        if (!parent) return;
        if (targetLane === row.lane) parent.up = true;
        else if (!parent.forks.includes(row.lane)) parent.forks.push(row.lane);
        return;
      }
      if (targetLane === null) return;
      if (targetLane === row.lane) return;
      row.merges.push(targetLane);
      run(targetLane, i + 1, j);
      const parent = out[j];
      if (parent) parent.up = true;
    });
  });
  // Prices or load that moved after the newest scan of the main line hang above it.
  const head = rows.findIndex((r) => r.kind === "scan" && laneOf(r.scan.branch) === 0);
  const above = out.slice(0, Math.max(0, head)).filter((r) => r.kind === "event");
  above.forEach((r, i) => {
    r.down = true;
    r.up = i > 0;
  });
  const top = out[head];
  if (above.length && top) {
    top.up = true;
    run(0, out.indexOf(above[0] ?? top) + 1, head);
  }
  return { rows: out, lanes: Math.max(1, ...out.map((r) => Math.max(r.lane, ...r.through) + 1)) };
}
