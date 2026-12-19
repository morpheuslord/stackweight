/**
 * One yaml.Document is the source of truth for a definition set. The input menu edits
 * nodes in it and the script panel edits its text, so comments and key order in the
 * script survive form edits.
 */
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
}

export interface RelationDef {
  index: number;
  op: string;
  target: string | null;
  via: string | null;
  extra: Record<string, unknown>;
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
  }));
}

export function readRelations(doc: DefDoc): RelationDef[] {
  const rel = plain(doc).relations;
  if (!Array.isArray(rel)) return [];
  return rel.map((r: Record<string, unknown>, index) => {
    const { op, to, via, ...extra } = r;
    return { index, op: str(op) ?? "", target: str(to), via: str(via), extra };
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
