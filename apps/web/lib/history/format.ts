import type { ScanSummary } from "../api/types";
import { money } from "../format";

/** Under half a cent there is nothing to show. */
const NOTHING = 0.005;

/** Dollars as the history shows them: whole, or with cents while they are small. */
export function dollars(n: number | null | undefined): string {
  if (n === null || n === undefined) return "not priced";
  const abs = Math.abs(n);
  return `${n < 0 ? "−" : ""}${money(abs, { cents: abs >= NOTHING && abs < 10 && abs % 1 !== 0 })}`;
}

export type DeltaTone = "up" | "down" | "zero" | "open";

/** "+$35", "−$107", "$0" or "not priced", and whether it costs more or less. */
export function delta(n: number | null | undefined): { text: string; tone: DeltaTone } {
  if (n === null || n === undefined) return { text: "not priced", tone: "open" };
  if (Math.abs(n) < NOTHING) return { text: "$0", tone: "zero" };
  return n > 0 ? { text: `+${dollars(n)}`, tone: "up" } : { text: dollars(n), tone: "down" };
}

export const whole = (n: number): string => Math.round(n).toLocaleString("en-US");

/** Users held, to two or three figures: a limit is never known to the single user. */
export function users(n: number | null | undefined): string {
  if (n === null || n === undefined) return "not known";
  if (n < 100) return whole(n);
  const step = 10 ** Math.max(0, Math.floor(Math.log10(n)) - 2);
  return whole(Math.round(n / step) * step);
}

/** "24 Dec, 18:40", in the reader's own time zone. */
export function when(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function day(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

/** What a scan is called in lists: its name, else its message, else its number. */
export function scanTitle(s: Pick<ScanSummary, "name" | "message" | "number">): string {
  return s.name ?? s.message ?? `Scan #${String(s.number)}`;
}

/** "Scan #14, main: Third API server (live)" for a choice in a list. */
export function scanOption(s: ScanSummary): string {
  const title = s.name ?? s.message;
  return `Scan #${String(s.number)}, ${s.branch}${title ? `: ${title}` : ""}${s.live ? " (live)" : ""}`;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${whole(n)} ${n === 1 ? one : many}`;
}

/** "a", "a and b", "a, b and c"; a long list ends in "and 4 more". */
export function listed(items: string[], max = 3): string {
  if (items.length > max + 1)
    return `${items.slice(0, max).join(", ")} and ${String(items.length - max)} more`;
  if (items.length < 2) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1) ?? ""}`;
}
