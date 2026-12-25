import type { Change, Step, StepKind } from "../api/types";

export const GROUPS: { title: string; note: string; kinds: StepKind[] }[] = [
  {
    title: "Edited in the code",
    note: "What somebody changed in the files",
    kinds: ["add", "remove", "change"],
  },
  {
    title: "Moved because of those edits",
    note: "Nobody edited these, but their use changed",
    kinds: ["follow"],
  },
  { title: "Load definition", note: "What you say your users do", kinds: ["load"] },
  { title: "Provider prices", note: "Same resource, new price list", kinds: ["price"] },
  {
    title: "Priced for the first time",
    note: "Not a rise: the older total was missing it",
    kinds: ["priced"],
  },
];

/** Steps of a group shown before "Show all". */
export const SHOWN = 12;

export interface BridgeRow {
  step: Step | null;
  /** Several small steps drawn as one until the group is opened. */
  rest: Step[];
  usd: number | null;
  /** The running total before and after. */
  from: number;
  to: number;
}

export interface BridgeGroup {
  title: string;
  note: string;
  usd: number;
  rows: BridgeRow[];
}

export interface Bridge {
  groups: BridgeGroup[];
  low: number;
  high: number;
}

const total = (steps: Step[]): number => steps.reduce((a, s) => a + (s.usd ?? 0), 0);

/**
 * The way from one total to the other, group by group and the largest step first. Every row
 * starts where the one before it ended, so the last one ends on the new total.
 */
export function bridgeOf(change: Change, open: ReadonlySet<string> = new Set()): Bridge {
  let at = change.before.total_usd;
  const seen = [at];
  const groups = GROUPS.map((g) => ({
    ...g,
    steps: change.steps
      .filter((s) => g.kinds.includes(s.kind))
      .sort((a, b) => Math.abs(b.usd ?? 0) - Math.abs(a.usd ?? 0)),
  }))
    .filter((g) => g.steps.length > 0)
    .map((g): BridgeGroup => {
      const cut = open.has(g.title) || g.steps.length <= SHOWN + 1 ? g.steps.length : SHOWN;
      const rows = g.steps.slice(0, cut).map((step): BridgeRow => {
        const from = at;
        at += step.usd ?? 0;
        seen.push(at);
        return { step, rest: [], usd: step.usd, from, to: at };
      });
      const rest = g.steps.slice(cut);
      if (rest.length) {
        const from = at;
        const usd = total(rest);
        at += usd;
        seen.push(at);
        rows.push({ step: null, rest, usd, from, to: at });
      }
      return { title: g.title, note: g.note, usd: total(g.steps), rows };
    });
  const lo = Math.min(...seen);
  const hi = Math.max(...seen);
  const pad = Math.max((hi - lo) * 0.12, Math.max(hi, 1) * 0.004);
  return { groups, low: lo - pad, high: hi + pad };
}

const EDITS = new Set<StepKind>(["add", "remove", "change"]);

const OUTSIDE = { load: "What your users do", price: "What the providers charge" } as const;

/** What moved the price without an edit in the code: the load and the providers' prices. */
export function outside(change: Change): { what: string; usd: number }[] {
  return (["load", "price"] as const)
    .map((kind) => ({
      what: OUTSIDE[kind],
      usd: total(change.steps.filter((s) => s.kind === kind)),
    }))
    .filter((x) => Math.abs(x.usd) >= 0.5);
}

/** The largest rise and saving among the edits, and what was priced for the first time. */
export function highlights(change: Change): {
  rise: Step | null;
  saving: Step | null;
  first: { usd: number; labels: string[] } | null;
  edits: number;
} {
  const edits = change.steps.filter((s) => EDITS.has(s.kind));
  const by = [...edits].sort((a, b) => (b.usd ?? 0) - (a.usd ?? 0));
  const top = by[0];
  const low = by.at(-1);
  const priced = change.steps.filter((s) => s.kind === "priced");
  return {
    rise: top && (top.usd ?? 0) > 0 ? top : null,
    saving: low && (low.usd ?? 0) < 0 ? low : null,
    first: priced.length
      ? { usd: total(priced), labels: [...new Set(priced.map((s) => s.label))] }
      : null,
    edits: edits.reduce((a, s) => a + s.count, 0),
  };
}
