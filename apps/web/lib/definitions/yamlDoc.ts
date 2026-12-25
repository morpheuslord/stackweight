/**
 * One yaml.Document is the source of truth for a definition set. The input menu edits
 * nodes in it and the script panel edits its text, so comments and key order in the
 * script survive form edits.
 */
import { lineDiff } from "../history/diff";
import { readRequest, type RequestDef } from "./request";
import { isMap, isScalar, isSeq, parseDocument, type Document, type YAMLMap } from "yaml";

export type DefDoc = Document.Parsed;

export interface DriverDef {
  name: string;
  kind: "count" | "rate";
  value: number;
  per: string | null;
  every: string | null;
}

export interface ActionDef {
  name: string;
  rate: string;
  latency_ms: number | null;
  ops: Record<string, string | number>;
  request: RequestDef | null;
}

export interface RelationDef {
  index: number;
  op: string;
  /** The `to` address or pattern; null when `to` is a selector or not set. */
  target: string | null;
  via: string | null;
  /** `to` as text, a selector written as `{type=..., tags=k=v}` as the server writes it. */
  targetLabel: string | null;
  /** `via` as text, several gateways joined with commas. */
  viaLabel: string | null;
  /** `to` in plain words for the form, e.g. "aws_instance with role=api". */
  targetText: string | null;
  /** `via` in plain words for the form. */
  viaText: string | null;
  extra: Record<string, unknown>;
}

/** A target in plain words: an address as it is, a selector as its type and tags. */
export function plainTarget(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    const parts = value.map(plainTarget).filter((v): v is string => v !== null);
    return parts.length ? parts.join(" and ") : null;
  }
  if (!value || typeof value !== "object") return null;
  const { type, tags, derived } = value as Record<string, unknown>;
  if (typeof type !== "string") return null;
  const pairs =
    tags && typeof tags === "object"
      ? Object.entries(tags as Record<string, unknown>)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([k, v]) => `${k}=${String(v)}`)
      : [];
  const base = pairs.length ? `${type} with ${pairs.join(", ")}` : `every ${type}`;
  return typeof derived === "string" ? `the ${derived} of ${base}` : base;
}

/** A route (`to`, then `then` onwards, with an optional `split`) in plain words. */
export function plainRoute(value: unknown): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return plainTarget(value);
  const r = value as Record<string, unknown>;
  if (!("to" in r)) return plainTarget(value);
  const head = plainTarget(r.to);
  if (head === null) return null;
  const split = r.split === "even" ? " (split evenly)" : "";
  const next = "then" in r ? plainRoute(r.then) : null;
  return next ? `${head}${split}, then ${next}` : `${head}${split}`;
}

const pct = (v: unknown): string =>
  typeof v === "number" ? `${String(Math.round(v * 1000) / 10)}%` : String(v);

/** A relation's other settings (actions, cache misses, onward routes, copies) in plain words. */
export function relationDetails(extra: Record<string, unknown>): string[] {
  const out: string[] = [];
  const used = new Set<string>();
  const take = (k: string): unknown => {
    used.add(k);
    return extra[k];
  };
  const actions = take("actions");
  if (Array.isArray(actions) && actions.length)
    out.push(`only for ${actions.map(String).join(", ")}`);
  const then = take("then");
  const thenText = then === undefined ? null : plainRoute(then);
  if (thenText) out.push(`then ${thenText}`);
  const missRatio = take("miss_ratio");
  const missTo = take("miss_to");
  const missText = missTo === undefined ? null : plainRoute(missTo);
  if (missRatio !== undefined || missText)
    out.push(
      `${missRatio !== undefined ? `${pct(missRatio)} miss` : "misses"}${missText ? ` and go to ${missText}` : ""}`,
    );
  const replicate = take("replicate_to");
  const replicateText = replicate === undefined ? null : plainTarget(replicate);
  if (replicateText) out.push(`copied to ${replicateText}`);
  const split = take("split");
  if (split === "even") out.push("split evenly");
  const bytes = take("bytes_each");
  if (typeof bytes === "string" || typeof bytes === "number") out.push(`${String(bytes)} each`);
  for (const [k, v] of Object.entries(extra).filter(([key]) => !used.has(key)))
    out.push(
      `${k} ${typeof v === "string" || typeof v === "number" ? String(v) : (plainRoute(v) ?? JSON.stringify(v))}`,
    );
  return out;
}

/** A target as text: an address as it is, a selector as the server writes it in messages. */
export function targetLabel(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    const parts = value.map(targetLabel).filter((v): v is string => v !== null);
    return parts.length ? parts.join(", ") : null;
  }
  if (!value || typeof value !== "object") return null;
  const { type, tags, derived } = value as Record<string, unknown>;
  if (typeof type !== "string") return null;
  const pairs =
    tags && typeof tags === "object"
      ? Object.entries(tags as Record<string, unknown>)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([k, v]) => `${k}=${String(v)}`)
      : [];
  const tagText = pairs.length ? `, tags=${pairs.join(",")}` : "";
  const derivedText = typeof derived === "string" ? `, derived=${derived}` : "";
  return `{type=${type}${tagText}${derivedText}}`;
}

export function parse(text: string): DefDoc {
  return parseDocument(text, { keepSourceTokens: true });
}

function plain(doc: DefDoc): Record<string, unknown> {
  const js: unknown = doc.toJS({ maxAliasCount: 0 });
  return js && typeof js === "object" ? (js as Record<string, unknown>) : {};
}

const num = (v: unknown, fallback = 0): number =>
  typeof v === "number" ? v : Number(v ?? fallback) || fallback;
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);

export function readDrivers(doc: DefDoc): DriverDef[] {
  const drivers = plain(doc).drivers;
  if (!drivers || typeof drivers !== "object") return [];
  return Object.entries(drivers as Record<string, Record<string, unknown>>).map(([name, d]) => ({
    name,
    kind: d.kind === "rate" ? "rate" : "count",
    value: num(d.value),
    per: str(d.per),
    every: str(d.every),
  }));
}

export function readActions(doc: DefDoc): ActionDef[] {
  const actions = plain(doc).actions;
  if (!actions || typeof actions !== "object") return [];
  return Object.entries(actions as Record<string, Record<string, unknown>>).map(([name, a]) => ({
    name,
    rate: str(a.rate) ?? "",
    latency_ms: typeof a.latency_ms === "number" ? a.latency_ms : null,
    ops: (a.ops && typeof a.ops === "object" ? a.ops : {}) as Record<string, string | number>,
    request: readRequest(a.request),
  }));
}

export function readRelations(doc: DefDoc): RelationDef[] {
  const rel = plain(doc).relations;
  if (!Array.isArray(rel)) return [];
  return rel.map((r: Record<string, unknown>, index) => {
    const { op, to, via, ...extra } = r;
    return {
      index,
      op: str(op) ?? "",
      target: str(to),
      via: str(via),
      targetLabel: targetLabel(to),
      viaLabel: targetLabel(via),
      targetText: plainTarget(to),
      viaText: plainTarget(via),
      extra,
    };
  });
}

/** Sets drivers.<name>.<field>, keeping every comment and the order of keys. */
export function setDriverField(
  doc: DefDoc,
  name: string,
  field: "kind" | "value" | "per" | "every",
  value: string | number,
): void {
  doc.setIn(["drivers", name, field], value);
}

export function setActionRate(doc: DefDoc, name: string, rate: string): void {
  doc.setIn(["actions", name, "rate"], rate);
}

export function setRelationTarget(doc: DefDoc, index: number, target: string): void {
  doc.setIn(["relations", index, "to"], target);
}

export function addDriver(doc: DefDoc, name: string): void {
  const drivers = doc.get("drivers");
  if (!isMap(drivers)) doc.set("drivers", doc.createNode({}));
  const node = doc.createNode({ kind: "count", value: 0 }) as YAMLMap;
  node.flow = true;
  doc.setIn(["drivers", name], node);
}

const squeezed = (line: string): string =>
  line
    .replace(/\s+/g, " ")
    .replace(/([[{]) | (?=[\]}])/g, "$1")
    .trim();

/**
 * The text of an edited document in which every line that says the same as in `source` is still
 * written the same. The YAML writer has its own taste in spaces, and a change of one number
 * would otherwise read as a change of every line.
 */
export function textLike(doc: DefDoc, source: string): string {
  const written = doc.toString({ lineWidth: 0, flowCollectionPadding: /\{ /.test(source) });
  const old = source.split("\n");
  const now = written.split("\n");
  const out: string[] = [];
  let i = 0;
  let j = 0;
  for (const l of lineDiff(old.map(squeezed).join("\n"), now.map(squeezed).join("\n"), true)) {
    if (l.op === " ") out.push(old[i++] ?? "");
    else if (l.op === "+") out.push(now[j] ?? "");
    else i++;
    if (l.op !== "-") j++;
  }
  const text = out.join("\n");
  // Lines of two hands can disagree about how deep something is; then the writer's own text counts.
  const same = JSON.stringify(parse(text).toJS()) === JSON.stringify(doc.toJS());
  return same ? text : written;
}

/** 1-based line of the node at a path like "relations[6].to", or null when it is not found. */
export function lineOf(doc: DefDoc, text: string, path: string): number | null {
  const keys = path.split(".").flatMap((part) => {
    const m = /^([^[]+)((?:\[\d+\])*)$/.exec(part);
    if (!m) return [part];
    const idx = [...(m[2] ?? "").matchAll(/\[(\d+)\]/g)].map((x) => Number(x[1]));
    return [m[1] ?? part, ...idx];
  });
  let node: unknown = doc.contents;
  for (const k of keys) {
    if (isMap(node))
      node = node.items.find((p) => isScalar(p.key) && p.key.value === k)?.value ?? null;
    else if (isSeq(node) && typeof k === "number") node = node.items[k] ?? null;
    else return null;
  }
  const range = (node as { range?: [number, number, number] } | null)?.range;
  if (!range) return null;
  return text.slice(0, range[0]).split("\n").length;
}
