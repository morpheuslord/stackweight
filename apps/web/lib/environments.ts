import type { Environment } from "@/lib/api/types";

/** The names of a few files, without their folders where that is clear: "a, b and 2 more". */
export function namesOf(files: string[]): string {
  const all = [...new Set(files)];
  const base = all.map((f) => f.split("/").pop() ?? f);
  const names = new Set(base).size === all.length ? base : all;
  if (names.length > 3)
    return `${names.slice(0, 3).join(", ")} and ${String(names.length - 3)} more`;
  const last = names.at(-1) ?? "";
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${last}` : last;
}

/** What to call the values of an environment: the parameter that names it, or its files. */
export function valuesOf(e: Environment): string {
  return e.setting ? `${e.setting}=${e.name}` : namesOf(e.files ?? []);
}

type Change = NonNullable<Environment["sets"]>[number];

/** One setting that values which are not in use would change. */
export function changeText(c: Change): string {
  if (!c.attribute) return `adds ${c.address}`;
  if (c.attribute === "count")
    return `makes ${c.value ?? "?"} of ${c.address} (there are ${c.now ?? "?"} now)`;
  const now = c.now === null || c.now === undefined ? "" : ` (${c.now} now)`;
  return `sets ${c.attribute} of ${c.address} to ${c.value ?? "?"}${now}`;
}

/** Each environment once, whichever deployments have it. */
export function byName(all: Environment[]): Environment[] {
  const out = new Map<string, Environment>();
  for (const e of all) {
    if (e.unread) continue;
    const seen = out.get(e.name);
    out.set(
      e.name,
      seen
        ? {
            ...seen,
            files: [...new Set([...(seen.files ?? []), ...(e.files ?? [])])],
            sets: [...(seen.sets ?? []), ...(e.sets ?? [])],
          }
        : e,
    );
  }
  return [...out.values()];
}
