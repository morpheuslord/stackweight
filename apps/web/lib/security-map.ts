/** Words for the security map, shared by its page and the diagram. */
import type { Running, SecurityMap, SecurityProblem } from "./api/security-source";
import { portsText } from "./access";

export type Action = SecurityProblem["action"];

export const ACTIONS: Action[] = ["now", "soon", "look", "fine"];

export const ACTION_HEAD: Record<Action, string> = {
  now: "Fix now",
  soon: "Fix soon",
  look: "Look at it",
  fine: "Fine as it is",
};

export const ACTION_ABOUT: Record<Action, string> = {
  now: "The internet gets to data or to full rights, and the code does not want it.",
  soon: "Open, and not so in the code, or open on a port that few should reach.",
  look: "The cloud is not as the code says, or nobody could tell. Nothing is open by it.",
  fine: "Something would be open, and something else on the way stops it.",
};

/** The colour of what to do: red and amber mean something is open, the rest has none. */
export const ACTION_TONE = { now: "high", soon: "mid", look: "neutral", fine: "low" } as const;

export const ORIGIN: Record<string, string> = {
  by_hand: "Changed by hand since the code was applied.",
  not_applied: "The code was changed and is not applied yet.",
  both: "Both the code and the running cloud changed.",
};

export const GATE: Record<string, string> = {
  address: "Address",
  route: "Route",
  network: "Network rules",
  firewall: "Firewall",
  listens: "Listener",
  filter: "Web firewall",
  setting: "Setting",
};

/** "ports 22 and 443", as a sentence would have it; empty when a service has no ports. */
export const openOn = (ports: string | null | undefined): string => (ports ? portsText(ports) : "");

/** Whether what is open now is open in the code as well. */
export function inCode(row: Running, map: SecurityMap): string {
  if (!row.code_level || row.code_level === "unknown") return "the code does not say";
  if (row.code_level !== "internet") return "closed in the code";
  const wider = map.differences.some((d) => d.kind === "opened" && d.affects.includes(row.address));
  return wider ? "more open than the code" : "as in the code";
}

/** The problems of a resource, the most pressing first. */
export const problemsOf = (map: SecurityMap, address: string): SecurityProblem[] =>
  map.problems.filter((p) => p.resources.includes(address));
