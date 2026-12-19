import type { Evaluation } from "../api/types";
import { count } from "../format";
import type { ActionDef, RelationDef } from "./yamlDoc";

export interface PreviewLine {
  depth: number;
  text: string;
  warning?: boolean;
}

/** Explains one action: its rate, then each operation it causes and where the relations send it. */
export function previewTrace(
  action: ActionDef,
  relations: RelationDef[],
  evaluation: Evaluation,
  knownTargets: Set<string>,
): PreviewLine[] {
  const rate = evaluation.load.actions[action.name] ?? 0;
  const lines: PreviewLine[] = [
    { depth: 0, text: `${action.name} ${count(rate)}/s = ${action.rate}` },
  ];
  for (const [op, amount] of Object.entries(action.ops)) {
    const n = typeof amount === "number" ? amount : Number.parseFloat(amount);
    const perSecond = Number.isFinite(n)
      ? `${count(rate * n)}/s`
      : `${String(amount)} × ${count(rate)}/s`;
    const rels = relations.filter((r) => r.op === op);
    if (!rels.length) {
      lines.push({
        depth: 1,
        text: `${op} ${perSecond}: no relation routes it, so no resource carries it`,
        warning: true,
      });
      continue;
    }
    for (const r of rels) {
      const where = r.target ?? r.via ?? "?";
      const unknown = r.target !== null && !knownTargets.has(r.target);
      lines.push({
        depth: 1,
        text: `${op} ${perSecond} ${r.via ? "via" : "to"} ${where}${unknown ? ": matches no resource in the scan" : ""}`,
        warning: unknown,
      });
    }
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
