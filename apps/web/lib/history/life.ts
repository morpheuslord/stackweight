import type { JSONValue, ResourceVersion } from "../api/types";

export interface ValueSet {
  name: string;
  value: JSONValue;
  /** The scan that set it last. */
  by: ResourceVersion;
}

/** Every setting that ever changed, with its value now and who set it, the latest first. */
export function lastSet(versions: ResourceVersion[]): ValueSet[] {
  const out = new Map<string, ValueSet>();
  for (const v of versions)
    for (const a of v.attributes) {
      out.delete(a.name);
      out.set(a.name, { name: a.name, value: a.after, by: v });
    }
  return [...out.values()].reverse();
}

/** The difference to the version before; null at the start or when a price is missing. */
export function deltaOf(versions: ResourceVersion[], i: number): number | null {
  const now = versions[i];
  const before = versions[i - 1];
  if (!now || !before) return null;
  if (now.status === "removed") return before.usd === null ? null : -before.usd;
  if (now.status === "added") return now.usd;
  return now.usd === null || before.usd === null ? null : now.usd - before.usd;
}
