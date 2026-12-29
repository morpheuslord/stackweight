/** What a scan leaves for a person to check, each thing once: figures, open values and gaps. */
import type { Estimate, LeftOut, LineItem, UnknownItem, UnpricedNote } from "./api/types";
import { providerOfType, shortType } from "./providers";

/** One resource that a usage figure is for. */
export interface FigureUse {
  address: string;
  /** The figure worked out for it; null when there is none, so its charge has no price. */
  value: number | null;
  low: number | null;
  high: number | null;
  /** What the charges that rest on it cost; null without a price. */
  monthly: number | null;
}

/** One usage figure and every resource it is needed for. */
export interface FigureRow {
  key: string;
  uses: FigureUse[];
  /** What it adds to the bill over all its resources; null when none of it has a price. */
  monthly: number | null;
  /** Its cost at the lowest and highest figures. */
  low: number | null;
  high: number | null;
  /** How it was worked out; null when somebody has to give it. */
  reason: string | null;
  reference: string | null;
}

/** Things without a price that share one reason. */
export interface GapRow {
  what: string;
  count: number;
  reason: string;
  /** Addresses, or the place in the code. */
  where: string[];
}

export interface Review {
  figures: FigureRow[];
  values: UnknownItem[];
  gaps: GapRow[];
  notes: UnknownItem[];
  /** Values that no price and no limit reads. */
  others: UnknownItem[];
  /** How many things there are to check: everything but the notes and the others. */
  count: number;
}

const isBytes = (key: string) => /(^|_)bytes(_|$)/.test(key);

/** The unit a figure is typed in, and how many of the server's units one of it is. */
export function figureUnit(key: string): { unit: string | null; per: number } {
  if (isBytes(key)) return { unit: "GB", per: 1e9 };
  if (/_ms(_|$)/.test(key)) return { unit: "ms", per: 1 };
  if (/_gib(_|$)/.test(key)) return { unit: "GiB", per: 1 };
  return { unit: null, per: 1 };
}

/** The name of a figure in words: "Configuration items a month". */
export function figureName(key: string): string {
  const words = key
    .replace(/_per_month$/, " a month")
    .replace(/_(ms|gib)(?=_|$)/, "")
    .replace(/(^|_)bytes(?=_|$)/, "$1data")
    .replaceAll("_", " ")
    .trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** A resource's own name without the modules and folders it is in: "topic alerts[0]". */
export function shortAddress(address: string): string {
  const parts = address.match(/[^.[\]:]+(?:\[[^\]]*\])*/g) ?? [address];
  const at = parts.findLastIndex((p) => providerOfType(p) !== null);
  const type = parts[at];
  if (type === undefined) return address;
  const name = parts.slice(at + 1).join(".");
  const noun = shortType(type).replaceAll("_", " ");
  return name ? `${noun} ${name}` : noun;
}

const typeOf = (address: string): string =>
  address.split(/[.:]/).findLast((p) => providerOfType(p) !== null) ?? address;

function addUse(rows: Map<string, FigureRow>, key: string, use: FigureUse) {
  const row = rows.get(key) ?? {
    key,
    uses: [],
    monthly: null,
    low: null,
    high: null,
    reason: null,
    reference: null,
  };
  const same = row.uses.find((u) => u.address === use.address);
  if (same) {
    if (use.monthly !== null) same.monthly = (same.monthly ?? 0) + use.monthly;
    same.value ??= use.value;
    same.low ??= use.low;
    same.high ??= use.high;
  } else row.uses.push({ ...use });
  if (use.monthly !== null) row.monthly = (row.monthly ?? 0) + use.monthly;
  rows.set(key, row);
  return row;
}

function figureRows(items: LineItem[], notes: UnpricedNote[]): FigureRow[] {
  const rows = new Map<string, FigureRow>();
  for (const li of items) {
    for (const f of li.worked_out?.figures ?? []) {
      const use = { address: li.address, value: f.value, low: f.low, high: f.high };
      const row = addUse(rows, f.key, { ...use, monthly: li.monthly });
      row.reason ??= f.reason;
      row.reference ??= f.reference;
      if (li.worked_out && li.monthly !== null) {
        row.low = (row.low ?? 0) + li.worked_out.low;
        row.high = (row.high ?? 0) + li.worked_out.high;
      }
    }
  }
  for (const n of notes) {
    for (const key of n.usage_keys) {
      addUse(rows, key, { address: n.address, value: null, low: null, high: null, monthly: null });
    }
  }
  const missing = (r: FigureRow) => r.uses.some((u) => u.value === null);
  return [...rows.values()].sort(
    (a, b) =>
      Number(missing(b)) - Number(missing(a)) ||
      (b.monthly ?? 0) - (a.monthly ?? 0) ||
      a.key.localeCompare(b.key),
  );
}

function gapRows(leftOut: LeftOut[], notes: UnpricedNote[]): GapRow[] {
  const rows = new Map<string, GapRow>();
  for (const x of leftOut) {
    const key = `${x.what}\u0000${x.reason}`;
    const place = x.file ? `${x.file}${x.line ? `:${String(x.line)}` : ""}` : null;
    const row = rows.get(key);
    if (row) {
      row.count += x.count;
      if (place && !row.where.includes(place)) row.where.push(place);
    } else {
      rows.set(key, {
        what: x.what,
        count: x.count,
        reason: x.reason,
        where: place ? [place] : [],
      });
    }
  }
  const told = new Set(leftOut.map((x) => x.what));
  for (const n of notes) {
    if (n.usage_keys.length > 0) continue; // it is among the figures
    const type = typeOf(n.address);
    if (n.code === "not_in_catalog" && told.has(type)) continue;
    const key = `${n.code}\u0000${n.message}\u0000${n.code === "not_in_catalog" ? type : ""}`;
    const row = rows.get(key);
    if (row) {
      if (row.where.includes(n.address)) continue;
      row.count += 1;
      row.where.push(n.address);
    } else {
      const what = n.code === "not_in_catalog" ? type : shortAddress(n.address);
      rows.set(key, { what, count: 1, reason: n.message, where: [n.address] });
    }
  }
  return [...rows.values()].sort((a, b) => b.count - a.count || a.what.localeCompare(b.what));
}

/** Whether a value keeps a charge without a price: a charge that reads it has none. */
export function blocksPrice(item: UnknownItem, estimate: Estimate): boolean {
  if (item.read_by !== "price") return false;
  const readers = new Set(item.readers);
  const own = item.variable === null ? item.attribute?.split(".")[0] : undefined;
  return estimate.line_items.some(
    (li) =>
      li.monthly === null &&
      readers.has(li.address) &&
      Object.entries(li.sources).some(
        ([name, source]) => source === "unknown" && (own === undefined || name.startsWith(own)),
      ),
  );
}

/** Sort a scan's open ends by what they are; nothing shows in two places. */
export function review(items: UnknownItem[], estimate: Estimate | undefined): Review {
  const leftOut = estimate?.coverage.left_out ?? [];
  const unpriced = estimate?.unpriced_notes ?? [];
  const figures = figureRows(estimate?.line_items ?? [], unpriced);
  const values = items.filter((i) => i.group === "variable" || i.group === "attribute");
  // A charge that waits for one of the open values is told there.
  const waiting = new Set(
    estimate ? values.filter((v) => blocksPrice(v, estimate)).flatMap((v) => v.readers) : [],
  );
  const gaps = gapRows(
    leftOut,
    unpriced.filter((n) => n.code !== "value_unknown" || !waiting.has(n.address)),
  );
  if (estimate) {
    const rank = (i: UnknownItem) => (blocksPrice(i, estimate) ? 0 : i.read_by === "price" ? 1 : 2);
    values.sort((a, b) => rank(a) - rank(b) || b.readers.length - a.readers.length);
  }
  const said = leftOut.map((x) => x.reason);
  const notes = items.filter(
    (i) => i.group === "note" && !said.some((reason) => i.detail.endsWith(reason)),
  );
  return {
    figures,
    values,
    gaps,
    notes,
    others: items.filter((i) => i.group === "other"),
    count: figures.length + values.length + gaps.length,
  };
}

/** Usage figures with those of `more` added or put in place. */
export function mergeUsage(
  base: Record<string, Record<string, number>> = {},
  more: Record<string, Record<string, number>> = {},
): Record<string, Record<string, number>> {
  const out = { ...base };
  for (const [address, figures] of Object.entries(more)) {
    out[address] = { ...(out[address] ?? {}), ...figures };
  }
  return out;
}
