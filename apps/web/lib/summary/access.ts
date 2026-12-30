import { allowed, REACH_WORD } from "../access";
import type { Evaluation, GraphView, ReachLevel } from "../api/types";
import { named, refTo, subject } from "./names";
import { listOf, plural, type Point, type Sentence, type Summary } from "./text";

const EDGE_ONLY: ReachLevel[] = ["cloudflare", "cloudfront"];
/** Most resources one list names before it says how many more there are. */
const TOP = 6;

/** A server sentence with each address it names as a link to that resource. */
export function linked(view: GraphView, message: string): Sentence {
  const found = view.resources
    .map((r) => r.address)
    .filter((a) => message.includes(a))
    .sort((a, b) => b.length - a.length);
  let parts: Sentence = [message];
  for (const address of found) {
    parts = parts.flatMap((p) => {
      if (typeof p !== "string") return [p];
      const pieces = p.split(address);
      return pieces.flatMap((piece, i) => (i ? [refTo(view, address), piece] : [piece]));
    });
  }
  return parts.filter((p) => p !== "");
}

function names(view: GraphView, addresses: string[]): Point[] {
  const points: Point[] = addresses.slice(0, TOP).map((a) => ({ text: [...named(view, a)] }));
  if (addresses.length > TOP)
    points.push({ text: [`${plural(addresses.length - TOP, "more resource")}.`] });
  return points;
}

type Check = Evaluation["access"][number];

/**
 * Steps refused for the same reason on the way to the same target, one entry for each kind of
 * resource they start from: four servers behind one rule are one thing to fix.
 */
function alike(view: GraphView, checks: Check[]): { first: Check; others: number }[] {
  const types = new Map(view.resources.map((r) => [r.address, r.type]));
  const out = new Map<string, { first: Check; from: Set<string> }>();
  for (const c of checks) {
    const key = JSON.stringify([types.get(c.source) ?? c.source, c.target, c.reason]);
    const known = out.get(key);
    if (known) known.from.add(c.source);
    else out.set(key, { first: c, from: new Set([c.source]) });
  }
  return [...out.values()].map((g) => ({ first: g.first, others: g.from.size - 1 }));
}

/**
 * The Access view in words: what anyone can reach, what only an edge network can, the steps of
 * the load the rules refuse, and what is worth a look. Everything comes from the code's own
 * security groups, firewall rules, policies and roles.
 */
export function accessSummary(view: GraphView, evaluation: Evaluation): Summary {
  const access = view.access;
  if (!access || !access.reach.length) {
    return {
      title: "Access",
      lead: [
        access
          ? "No resource in this stack has rules that say who can reach it."
          : "The access map could not be read. Open the scan again to retry.",
      ],
      sections: [],
      details: [],
    };
  }
  const by = (levels: ReachLevel[]) =>
    access.reach.filter((r) => levels.includes(r.level)).map((r) => r.address);
  const open = by(["internet"]);
  const edge = by(EDGE_ONLY);
  const unknown = by(["unknown"]);
  const blocked = evaluation.access.filter((c) => allowed(c) === "no");
  const unsure = evaluation.access.filter((c) => allowed(c) === "unknown");
  const warnings = access.findings.filter((f) => f.severity === "warning");

  const lead: Sentence = [
    open.length
      ? `Anyone on the internet can reach ${plural(open.length, "resource")}`
      : "Nothing here can be reached by anyone on the internet",
    edge.length ? `, and ${plural(edge.length, "more")} only through an edge network` : "",
    ". ",
    blocked.length
      ? `The stack's own rules block ${plural(blocked.length, "step")} the load takes.`
      : evaluation.access.length
        ? `The rules allow every step of the load they decide (${String(evaluation.access.length)} checked).`
        : "",
  ];

  const sections: Summary["sections"] = [];
  if (blocked.length)
    sections.push({
      title: "Steps the rules block",
      points: alike(view, blocked).map(({ first: c, others }) => ({
        tone: "error" as const,
        text: [
          ...subject(view, c.source),
          others ? ` and ${plural(others, "more")} like it` : "",
          " cannot reach ",
          refTo(view, c.target),
          c.reason ? `: ${c.reason.replace(/\.$/, "")}.` : ".",
        ],
      })),
    });
  if (warnings.length)
    sections.push({
      title: "Worth a look",
      points: warnings
        .filter((f) => f.code !== "path_not_allowed")
        .map((f) => ({ tone: "warn" as const, text: linked(view, f.message) })),
    });
  if (open.length) sections.push({ title: "Open to anyone", points: names(view, open) });
  if (edge.length)
    sections.push({
      title: "Only through an edge network",
      points: edge.map((a) => {
        const front = access.reach.find((r) => r.address === a)?.front ?? [];
        return {
          text: [
            ...named(view, a),
            ...(front.length ? [", behind ", ...listOf(front.map((f) => [refTo(view, f)]))] : []),
            ".",
          ],
        };
      }),
    });
  if (unknown.length || unsure.length)
    sections.push({
      title: "The code does not say",
      points: [
        ...unknown.map((a) => ({
          text: [
            ...named(view, a),
            `: ${access.reach.find((r) => r.address === a)?.origins[0]?.name ?? "its rules could not be read"}.`,
          ],
        })),
        ...unsure.map((c) => ({
          text: [
            "Whether ",
            refTo(view, c.source),
            " may reach ",
            refTo(view, c.target),
            c.reason ? `: ${c.reason.replace(/\.$/, "")}.` : ".",
          ],
        })),
      ],
    });

  return {
    title: "Access",
    lead,
    sections,
    details: [
      {
        caption: "Who can reach each resource",
        headers: ["Resource", "Reached by", "Rules"],
        rows: access.reach.map((r) => [
          r.address,
          REACH_WORD[r.level],
          r.origins.map((o) => `${o.name ?? o.kind} on ${o.ports}`).join("; ") || "none",
        ]),
      },
      {
        caption: "What each role may do",
        headers: ["Resource", "May do", "On"],
        rows: access.permissions.map((p) => [
          p.holder,
          p.known ? `${p.effect === "deny" ? "not " : ""}${p.actions.join(", ")}` : "not known",
          p.targets.join(", ") || p.resource || "anything",
        ]),
      },
    ],
  };
}
