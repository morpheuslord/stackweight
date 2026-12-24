import { allowed, REACH_WORD } from "../access";
import type { Lens, LensStyles } from "./types";

export const BLOCKED_EDGE_COLOR = "var(--band-high)";
export const UNSURE_EDGE_COLOR = "var(--warn)";

/**
 * Access: who can reach each resource, read from the stack's own rules, and whether those
 * rules let each step of the load through. A step they refuse is red and dashed; one they do
 * not settle is amber. Resources no rule speaks about recede.
 */
export const accessLens: Lens = (evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const findings = new Map<string, string[]>();
  for (const f of view.access?.findings ?? []) {
    if (f.severity !== "warning") continue;
    findings.set(f.address, [...(findings.get(f.address) ?? []), f.message]);
  }
  for (const r of view.access?.reach ?? []) {
    const finding = findings.get(r.address)?.join(" ");
    out.nodes[r.address] = {
      reach: { level: r.level, word: REACH_WORD[r.level], ...(finding ? { finding } : {}) },
    };
  }
  for (const r of view.resources) out.nodes[r.address] ??= { faded: true, note: "no rules" };

  const answers = new Map(
    evaluation.access.map((c) => [`${c.source}\u0000${c.target}`, allowed(c)] as const),
  );
  for (const e of view.edges) {
    const answer = answers.get(`${e.from}\u0000${e.to}`) ?? answers.get(`${e.to}\u0000${e.from}`);
    if (e.kind !== "data_flow") continue;
    if (answer === "no")
      out.edges[e.id] = { color: BLOCKED_EDGE_COLOR, dashed: true, width: 2, label: "blocked" };
    else if (answer === "unknown")
      out.edges[e.id] = { color: UNSURE_EDGE_COLOR, dashed: true, label: "not known" };
    else out.edges[e.id] = { width: 1.5 };
  }
  return out;
};
