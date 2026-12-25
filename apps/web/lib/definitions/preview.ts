import type { Evaluation } from "../api/types";
import { stepName } from "../diagram/requests";
import { count, duration, pace } from "../format";
import type { ActionDef, RelationDef } from "./yamlDoc";

export interface PreviewLine {
  depth: number;
  text: string;
  warning?: boolean;
}

/** The relations' `actions` list, or null when the relation takes every action. */
function actionsOf(relation: RelationDef): string[] | null {
  const list = relation.extra.actions;
  return Array.isArray(list) ? list.filter((a): a is string => typeof a === "string") : null;
}

/**
 * The relations that take `action`'s units of `op`: those that name the action, or, when none
 * does, those without an `actions` list.
 */
export function relationsFor(action: string, op: string, relations: RelationDef[]): RelationDef[] {
  const forOp = relations.filter((r) => r.op === op);
  const naming = forOp.filter((r) => actionsOf(r)?.includes(action));
  return naming.length ? naming : forOp.filter((r) => actionsOf(r) === null);
}

/** Explains one action: its rate, then each operation it causes and where the relations send it. */
export function previewTrace(
  action: ActionDef,
  relations: RelationDef[],
  evaluation: Evaluation,
  knownTargets: Set<string>,
): PreviewLine[] {
  // Null for an action that isn't saved yet: how often it happens is not known, and not zero.
  const rate = evaluation.load.actions[action.name] ?? null;
  const lines: PreviewLine[] = [
    {
      depth: 0,
      text: `${action.name}${rate === null ? "" : ` ${count(rate)}/s`} = ${action.rate}`,
    },
  ];
  for (const [op, amount] of Object.entries(action.ops)) {
    const n = typeof amount === "number" ? amount : Number.parseFloat(amount);
    const perSecond =
      rate === null
        ? `${String(amount)} each time`
        : Number.isFinite(n)
          ? `${count(rate * n)}/s`
          : `${String(amount)} × ${count(rate)}/s`;
    const rels = relationsFor(action.name, op, relations);
    if (!rels.length) {
      lines.push({
        depth: 1,
        text: `${op} ${perSecond}: no relation routes it, so no resource carries it`,
        warning: true,
      });
      continue;
    }
    for (const r of rels) {
      const where = r.targetLabel ?? r.viaLabel ?? "?";
      const unknown = r.target !== null && !knownTargets.has(r.target);
      lines.push({
        depth: 1,
        text: `${op} ${perSecond} ${r.targetLabel ? "to" : "via"} ${where}${unknown ? ": matches no resource in the scan" : ""}`,
        warning: unknown,
      });
    }
  }
  const traced = evaluation.load.requests.find((r) => r.action === action.name);
  for (const s of traced?.steps ?? []) {
    const nowhere = s.targets.length === 0;
    lines.push({
      depth: 1,
      text: `${stepName(s)} ${pace(s.per_second)}, ${duration(s.time_ms)}${s.kind === "compute" ? "" : ` at ${s.target}`}${nowhere ? ": matches no resource in the scan" : ""}`,
      ...(nowhere ? { warning: true } : {}),
    });
  }
  if (rate === null) {
    lines.push({ depth: 0, text: "save it to see how often this happens" });
    return lines;
  }
  if (action.latency_ms !== null) {
    lines.push({
      depth: 1,
      text: `connections ${count((rate * action.latency_ms) / 1000)} = ${count(rate)}/s × ${String(action.latency_ms)} ms`,
    });
  }
  lines.push({
    depth: 0,
    text: `peak × ${String(evaluation.load.peak_factor)} applies to utilisation only`,
  });
  return lines;
}
