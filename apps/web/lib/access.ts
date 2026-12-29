/** Words and checks for the access map, shared by the lens, the inspector and the summary. */
import type { AccessMap, PathCheck, PrivateWay, Reach, ReachLevel, Schema } from "./api/types";
import { providerLabel } from "./providers";

/** Who can reach a resource, short enough for a diagram node. */
export const REACH_WORD: Record<ReachLevel, string> = {
  internet: "anyone",
  cloudflare: "only Cloudflare",
  cloudfront: "only CloudFront",
  addresses: "named addresses",
  network: "private network",
  closed: "nobody",
  unknown: "not known",
};

/** The same as a sentence about the resource. */
export const REACH_SENTENCE: Record<ReachLevel, string> = {
  internet: "Anyone on the internet can reach it.",
  cloudflare: "Only Cloudflare can reach it; everyone else has to come through Cloudflare.",
  cloudfront: "Only CloudFront can reach it; everyone else has to come through the CDN.",
  addresses: "Only the addresses its rules name can reach it.",
  network: "Only its own private network can reach it.",
  closed: "No rule lets anyone reach it from outside its account.",
  unknown: "The code does not say who can reach it.",
};

type OriginKind = Schema<"OriginKind">;
const ORIGIN_WORD: Record<OriginKind, string> = {
  internet: "Any address",
  cloudflare: "Cloudflare's addresses",
  cloudfront: "CloudFront",
  addresses: "Named addresses",
  network: "Private addresses",
  group: "Members of a security group",
  service: "A cloud service",
  unknown: "Not known",
};

/** Who one rule lets in: its own words where the code gives them. */
export function originText(origin: { kind: OriginKind; name?: string | null }): string {
  return origin.name ?? ORIGIN_WORD[origin.kind];
}

/** "port 443", "ports 80 and 443", "every port". */
export function portsText(ports: string): string {
  if (ports === "all") return "every port";
  return /[,-]| and /.test(ports) ? `ports ${ports}` : `port ${ports}`;
}

export function reachOf(access: AccessMap | null, address: string): Reach | null {
  return access?.reach.find((r) => r.address === address) ?? null;
}

/** The ways in that are not open to the internet and that lead to, or run on, a resource. */
export function privateWaysOf(access: AccessMap | null, address: string): PrivateWay[] {
  return (access?.private ?? []).filter(
    (w) => w.address === address || w.targets.includes(address) || w.runs_on.includes(address),
  );
}

/** "Developers, through Twingate": who one private way lets in. */
export function wayText(way: PrivateWay): string {
  const who = way.who.length ? way.who.join(", ") : "People the code does not name";
  return `${who}, through ${providerLabel(way.service)}`;
}

/** The network and permission answers together: one no is a no, then one unknown is unknown. */
export function allowed(check: PathCheck): "yes" | "no" | "unknown" {
  const answers = [check.network, check.permission];
  return answers.includes("no") ? "no" : answers.includes("unknown") ? "unknown" : "yes";
}

/** The checks of the steps between one of `from` and one of `to`. */
export function checksBetween(checks: PathCheck[], from: string[], to: string[]): PathCheck[] {
  const a = new Set(from);
  const b = new Set(to);
  return checks.filter(
    (c) => (a.has(c.source) && b.has(c.target)) || (b.has(c.source) && a.has(c.target)),
  );
}

/** The worst answer of several checks; null when no rule speaks about them. */
export function worst(checks: PathCheck[]): "yes" | "no" | "unknown" | null {
  if (!checks.length) return null;
  const answers = checks.map(allowed);
  return answers.includes("no") ? "no" : answers.includes("unknown") ? "unknown" : "yes";
}
