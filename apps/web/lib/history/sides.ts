import type { Branch, ScanSummary } from "../api/types";

/** One side of a comparison: a scan by its number, or the newest scan of a branch. */
export interface Side {
  /** What the server is asked for, and what stands in the address. */
  ref: string;
  scan: ScanSummary;
  /** Set when the side follows a branch and not one scan. */
  branch: string | null;
  /** "Scan #14" or "cdk, scan #21". */
  title: string;
  /** "scan #14" or "cdk", inside a sentence. */
  short: string;
}

export function sideOf(ref: string, scans: ScanSummary[], branches: Branch[]): Side | null {
  const branch = branches.find((b) => b.name === ref);
  const scan = branch
    ? branch.head
    : scans.find(
        (s) =>
          String(s.number) === ref || s.id === ref || s.short_id === ref || s.tags.includes(ref),
      );
  if (!scan) return null;
  const n = String(scan.number);
  return branch
    ? { ref, scan, branch: branch.name, title: `${branch.name}, scan #${n}`, short: branch.name }
    : { ref: n, scan, branch: null, title: `Scan #${n}`, short: `scan #${n}` };
}

/**
 * Both sides of a comparison from what the address says. Without a `from`, a scan is compared
 * with the one before it; without anything, the live scan with the newest one on main.
 */
export function pickSides(
  from: string | null,
  to: string | null,
  scans: ScanSummary[],
  branches: Branch[],
): { from: Side | null; to: Side | null } {
  const ready = scans.filter((s) => s.status === "done").sort((a, b) => b.number - a.number);
  const main = branches.find((b) => b.protected)?.head ?? ready[0];
  const right = to
    ? sideOf(to, scans, branches)
    : main
      ? sideOf(String(main.number), scans, branches)
      : null;
  if (from) return { from: sideOf(from, scans, branches), to: right };
  const parent = scans.find((s) => s.id === right?.scan.parents[0]);
  const live = ready.find((s) => s.live && s.id !== right?.scan.id);
  const left = (to ? parent : (live ?? parent)) ?? ready.find((s) => s.id !== right?.scan.id);
  return { from: left ? sideOf(String(left.number), scans, branches) : null, to: right };
}
