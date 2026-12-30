/** Display formatting. Amounts are US dollars; `inCurrency` is for the one beside a total. */

const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const two = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function money(n: number | null | undefined, opts: { cents?: boolean } = {}): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "unknown";
  // Adding zero takes the minus off a zero.
  const shown = (opts.cents ? Math.round(n * 100) / 100 : Math.round(n)) + 0;
  return `$${opts.cents ? two.format(shown) : whole.format(shown)}`;
}

/** An amount already converted to another currency, whole, such as "₹108,000". */
export function inCurrency(n: number, code: string): string {
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: code,
      maximumFractionDigits: 0,
    }).format(n);
  } catch {
    // Not a code the browser takes: the server checks its form only.
    return `${code} ${whole.format(Math.round(n))}`;
  }
}

/**
 * A monthly total that may have unpriced items in it. A sum of only the priced items is never
 * shown as the whole cost: with nothing priced it reads "Unknown", and with some items
 * unpriced the note says the figure is partial and how many items are missing.
 */
export function costTotal(
  total: number | null | undefined,
  unpriced: number,
  opts: { cents?: boolean } = {},
): { text: string; note: string | null } {
  const items = unpriced === 1 ? "1 item" : `${count(unpriced)} items`;
  if (unpriced > 0 && (total === null || total === undefined || total <= 0))
    return { text: "Unknown", note: `${items} not priced` };
  if (unpriced > 0) return { text: money(total, opts), note: `Partial: ${items} not priced` };
  return { text: money(total, opts), note: null };
}

export function moneyCompact(n: number): string {
  if (Math.abs(n) >= 1000) return `$${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}k`;
  return money(n);
}

export function signedMoney(n: number): string {
  const s = money(Math.abs(n));
  return n > 0.5 ? `+${s}` : n < -0.5 ? `−${s}` : "±$0";
}

export function percent(u: number | null | undefined): string {
  if (u === null || u === undefined) return "n/a";
  return `${whole.format(Math.round(u * 100))}%`;
}

export function count(n: number | null | undefined): string {
  if (n === null || n === undefined) return "unknown";
  if (n >= 100) return whole.format(Math.round(n));
  return String(Math.round(n * 100) / 100);
}

export function rate(n: number, unit = "/s"): string {
  return `${count(n)}${unit}`;
}

/** "2 h ago" style relative time against a fixed now (passed in so renders are stable). */
export function ago(iso: string, now: Date): string {
  const s = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${String(Math.round(s / 60))} min ago`;
  if (s < 86_400) return `${String(Math.round(s / 3600))} h ago`;
  if (s < 2 * 86_400) return "yesterday";
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

/** Bytes in decimal units, as definitions write them: "700 B", "20 KB", "1.5 GB". */
export function dataSize(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = bytes;
  let i = 0;
  while (v >= 999.5 && i < units.length - 1) {
    v /= 1000;
    i += 1;
  }
  const digits = i === 0 || v >= 100 ? 0 : 1;
  return `${v.toLocaleString("en-US", { maximumFractionDigits: digits })} ${units[i] ?? "B"}`;
}

/** A time in milliseconds: "0.4 ms", "19 ms", "1.2 s". */
export function duration(ms: number): string {
  if (ms >= 999.5) return `${(ms / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 })} s`;
  return `${ms.toLocaleString("en-US", { maximumFractionDigits: ms < 10 ? 1 : 0 })} ms`;
}

/** An average rate in the unit that reads best: "4.63/s", "1.39/min", "2/h", "3/day". */
export function pace(perSecond: number): string {
  if (perSecond >= 1 || perSecond <= 0) return `${count(perSecond)}/s`;
  if (perSecond * 60 >= 1) return `${count(perSecond * 60)}/min`;
  if (perSecond * 3600 >= 1) return `${count(perSecond * 3600)}/h`;
  return `${count(perSecond * 86400)}/day`;
}

/** "an editor", "a viewer": a word with its article. */
export const withArticle = (word: string): string =>
  `${/^[aeiou]/i.test(word) ? "an" : "a"} ${word}`;
