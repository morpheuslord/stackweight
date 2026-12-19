import type { JSONValue, UnknownItem } from "@/lib/api/types";
import { parseFill } from "./FillField";

export interface Fills {
  attributes?: Record<string, Record<string, JSONValue>>;
  variables?: Record<string, JSONValue>;
}

/**
 * Turn typed values into scenario fills. A record with a bare variable fills the variable,
 * so every attribute that reads it resolves; anything else fills one attribute.
 */
export function buildFills(items: UnknownItem[], values: Record<string, string>): Fills {
  const attributes: Record<string, Record<string, JSONValue>> = {};
  const variables: Record<string, JSONValue> = {};
  for (const item of items) {
    if (!item.fill) continue;
    const parsed = parseFill(item.fill.kind, values[item.id] ?? "");
    if (parsed === undefined) continue;
    if (item.variable) {
      variables[item.variable] = parsed;
    } else if (item.address && item.attribute) {
      attributes[item.address] = { ...(attributes[item.address] ?? {}), [item.attribute]: parsed };
    }
  }
  const out: Fills = {};
  if (Object.keys(attributes).length > 0) out.attributes = attributes;
  if (Object.keys(variables).length > 0) out.variables = variables;
  return out;
}

export function fillCount(fills: Fills): number {
  const attrs = Object.values(fills.attributes ?? {}).reduce(
    (n, a) => n + Object.keys(a).length,
    0,
  );
  return attrs + Object.keys(fills.variables ?? {}).length;
}
