/** An action's `request` and the `services` of a definition set: read for the form, edited in place. */
import { isMap, type Document } from "yaml";
import { plainTarget } from "./yamlDoc";

export type StepField = "time" | "wait" | "send" | "receive";

export interface StepDef {
  /** Where it is in the document's `steps`. */
  index: number;
  kind: string;
  label: string | null;
  /** What it uses, in plain words; null for work on the CPU. */
  target: string | null;
  values: Record<StepField, string>;
  /** `share`, `times` and other settings the form shows without editing. */
  notes: string[];
}

export interface RequestDef {
  /** The way in, in plain words, ending with what handles it. */
  way: string[];
  body: string;
  reply: string;
  steps: StepDef[];
}

export const PRICE_FIELDS = ["per_month", "per_call", "per_gb_out"] as const;
export type PriceField = (typeof PRICE_FIELDS)[number];

export interface ServiceDef {
  name: string;
  label: string;
  /** What it is: "api at api.resend.com", "supabase_project", "snowflake_warehouse.reports". */
  what: string;
  price: Record<PriceField, string>;
  /** It has a price, or a type the catalog prices. */
  priced: boolean;
}

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | null =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : null;
const text = (v: unknown): string =>
  typeof v === "string" || typeof v === "number" ? String(v) : "";

export function readRequest(value: unknown): RequestDef | null {
  const r = obj(value);
  if (!r) return null;
  const path: unknown[] = Array.isArray(r.path) ? r.path : r.path === undefined ? [] : [r.path];
  const steps: unknown[] = Array.isArray(r.steps) ? r.steps : [];
  return {
    way: [...path, r.at].map(plainTarget).filter((t): t is string => t !== null),
    body: text(r.body),
    reply: text(r.reply),
    steps: steps.map((raw, index) => {
      const s = obj(raw) ?? {};
      const notes = [
        typeof s.share === "number" ? `in ${String(Math.round(s.share * 100))}% of requests` : "",
        s.times !== undefined ? `${text(s.times)} times` : "",
        s.scan !== undefined ? `reads ${text(s.scan)}` : "",
        s.alongside === true ? "at the same time as the step before" : "",
      ];
      return {
        index,
        kind: text(s.do),
        label: text(s.label) || null,
        target: plainTarget(s.to),
        values: {
          time: text(s.time),
          wait: text(s.wait),
          send: text(s.send),
          receive: text(s.receive),
        },
        notes: notes.filter(Boolean),
      };
    }),
  };
}

export function readServices(doc: Document.Parsed): ServiceDef[] {
  const services = obj(obj(doc.toJS({ maxAliasCount: 0 }))?.services);
  return Object.entries(services ?? {}).map(([name, raw]) => {
    const s = obj(raw) ?? {};
    const price = obj(s.price);
    const host = text(s.host);
    return {
      name,
      label: text(s.label) || name,
      what: text(s.resource) || text(s.type) || `${text(s.kind)}${host ? ` at ${host}` : ""}`,
      price: {
        per_month: text(price?.per_month),
        per_call: text(price?.per_call),
        per_gb_out: text(price?.per_gb_out),
      },
      priced: price !== null || s.type !== undefined,
    };
  });
}

/** Numbers stay numbers in the script; "20KB", "6ms" and small decimals stay as written. */
function scalar(value: string): string | number {
  const v = value.trim();
  return /^\d+$/.test(v) ? Number(v) : v;
}

function setOrDrop(doc: Document.Parsed, path: (string | number)[], value: string): void {
  if (value.trim() === "") doc.deleteIn(path);
  else doc.setIn(path, scalar(value));
}

export function setRequestSize(
  doc: Document.Parsed,
  action: string,
  field: "body" | "reply",
  value: string,
): void {
  setOrDrop(doc, ["actions", action, "request", field], value);
}

export function setStepField(
  doc: Document.Parsed,
  action: string,
  step: number,
  field: StepField,
  value: string,
): void {
  setOrDrop(doc, ["actions", action, "request", "steps", step, field], value);
}

/** Sets one price of a service; clearing the last one drops `price`, so it is unknown again. */
export function setServicePrice(
  doc: Document.Parsed,
  name: string,
  field: PriceField,
  value: string,
): void {
  const path = ["services", name, "price"];
  if (!isMap(doc.getIn(path))) {
    if (value.trim() === "") return;
    doc.setIn(path, doc.createNode({}));
  }
  setOrDrop(doc, [...path, field], value);
  const price = doc.getIn(path);
  if (isMap(price) && price.items.length === 0) doc.deleteIn(path);
}
