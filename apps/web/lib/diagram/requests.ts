/** What the Requests view draws: one request's steps on a time axis. Pure functions. */
import { checksBetween, worst } from "../access";
import type { GraphView, PathCheck, RequestPath, RequestStep } from "../api/types";
import { humanise } from "../summary/names";

export const KIND_WORDS: Record<string, string> = {
  compute: "Work on the CPU",
  call: "Call",
  db_read: "Read from the database",
  db_write: "Write to the database",
  cache_read: "Read from the cache",
  cache_write: "Write to the cache",
  object_get: "Get a file",
  object_put: "Store a file",
  queue_message: "Put on the queue",
  push_notification: "Send a push notification",
  scan: "Query the data",
};

/** The step's own name, or what it does in plain words. */
export function stepName(step: RequestStep): string {
  if (step.label) return step.label;
  const words = KIND_WORDS[step.kind] ?? humanise(step.kind);
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** One name for a group of resources: "api ×3", or the names in a row. */
export function groupName(view: GraphView, addresses: string[]): string {
  const labels = addresses.map(
    (a) =>
      view.resources.find((r) => r.address === a)?.label ??
      view.externals.find((x) => x.id === a)?.label ??
      a,
  );
  const stems = new Set(addresses.map((a) => a.replace(/\[[^\]]*\]$/, "")));
  if (labels.length > 1 && stems.size === 1) {
    const stem =
      (addresses[0] ?? "")
        .replace(/\[[^\]]*\]$/, "")
        .split(".")
        .at(-1) ?? "";
    return `${stem.replaceAll("_", " ")} ×${String(labels.length)}`;
  }
  return labels.length > 3
    ? `${labels.slice(0, 2).join(", ")} and ${String(labels.length - 2)} more`
    : labels.join(", ");
}

export interface Tick {
  at: number;
  /** 0 to 1 along the axis. */
  x: number;
}

/** Round time marks for an axis `span` milliseconds long: at most six, 1, 2 or 5 apart. */
export function ticks(span: number): Tick[] {
  if (span <= 0) return [{ at: 0, x: 0 }];
  const raw = span / 5;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => span / s <= 5.001) ?? 10 * power;
  const out: Tick[] = [];
  for (let i = 0; i * step <= span * 1.0001; i++) out.push({ at: i * step, x: (i * step) / span });
  return out;
}

/** When the last step ends: the axis a request is drawn on. */
export function spanOf(request: RequestPath): number {
  return Math.max(request.handler_ms, ...request.steps.map((s) => s.starts_ms + s.time_ms), 0.001);
}

/** Whether the rules let the handler take this step; null when no rule speaks about it. */
export function stepAnswer(
  checks: PathCheck[],
  request: RequestPath,
  step: RequestStep,
): { answer: "yes" | "no" | "unknown" | null; reason: string | null } {
  if (step.kind === "compute") return { answer: null, reason: null };
  const found = checksBetween(checks, request.at, step.targets);
  const answer = worst(found);
  const reason = found.find((c) => c.reason)?.reason ?? null;
  return { answer, reason };
}
