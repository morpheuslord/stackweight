import { dataSize } from "../format";
import type { BenchmarkEntry } from "./types";

const figure = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

/** "3,000 ops/s", "12.5 GB/s", or "formula" for a derived entry. */
export function capacityText(e: Pick<BenchmarkEntry, "capacity" | "unit">): string {
  if (e.capacity === null) return "From formula";
  if (e.unit === "B/s") return `${dataSize(e.capacity)}/s`;
  const n = e.capacity >= 1_000_000 ? compact.format(e.capacity) : figure.format(e.capacity);
  return `${n} ${e.unit}`;
}

/** "per partition" from "per_partition". */
export function scopeText(scope: string): string {
  return scope.replaceAll("_", " ");
}

/** "20 Dec 2026" from an ISO date, read as a calendar date (no time zone shift). */
export function dateText(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The host of a source URL, for a compact citation. */
export function hostOf(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).host.replace(/^www\./, "");
  } catch {
    return null;
  }
}
