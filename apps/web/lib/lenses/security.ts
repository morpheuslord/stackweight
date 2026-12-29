import type { ReachLevel } from "../api/types";
import { openOn, problemsOf } from "../security-map";
import type { Lens, LensStyles } from "./types";

/**
 * Security: what the internet reaches in the running cloud, and what is not as the code says. A
 * red frame is something open that should not be; an amber one is worth a look. What was not found
 * running recedes.
 */
export const securityLens: Lens = (_evaluation, view) => {
  const out: LensStyles = { nodes: {}, edges: {} };
  const map = view.security;
  if (!map) return out;
  for (const r of map.resources) {
    if (r.state === "unsure") {
      out.nodes[r.address] = { faded: true, note: "not matched" };
      continue;
    }
    const problems = problemsOf(map, r.address);
    const worst = problems[0];
    const level: ReachLevel =
      r.internet === "yes" ? "internet" : r.internet === "no" ? "closed" : "unknown";
    const word =
      r.state === "missing"
        ? "not running"
        : r.internet === "yes"
          ? `open, ${openOn(r.ports) || "anyone"}`
          : r.internet === "no"
            ? "closed"
            : "not known";
    out.nodes[r.address] = {
      reach: {
        level,
        word,
        ...(worst && worst.action !== "fine"
          ? {
              finding: problems.map((p) => p.title).join(" "),
              urgent: worst.action === "now" || worst.action === "soon",
            }
          : {}),
      },
    };
  }
  for (const r of view.resources)
    out.nodes[r.derived?.parent ?? r.address] ??= { faded: true, note: "not looked at" };
  return out;
};
