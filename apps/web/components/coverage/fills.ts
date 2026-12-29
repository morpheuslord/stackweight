import type { JSONValue, UnknownItem } from "@/lib/api/types";
import { figureUnit, type FigureRow } from "@/lib/review";
import { parseFill } from "./FillField";

export interface Fills {
  attributes?: Record<string, Record<string, JSONValue>>;
  variables?: Record<string, JSONValue>;
  usage?: Record<string, Record<string, number>>;
}

/** The input a figure is typed in: one for all its resources, or one for each. */
export const figureField = (key: string, address?: string): string =>
  `usage:${key}${address === undefined ? "" : `:${address}`}`;

/** A typed figure in the server's unit; undefined when it is empty or no figure. */
export function parseFigure(key: string, raw: string): number | undefined {
  const n = parseFill("number", raw);
  return typeof n === "number" && n >= 0 ? n * figureUnit(key).per : undefined;
}

/**
 * Turn typed values into scenario fills. A record with a bare variable fills the variable,
 * so every attribute that reads it resolves; anything else fills one attribute. A usage figure
 * goes to every resource it is for, unless one has its own.
 */
export function buildFills(
  items: UnknownItem[],
  values: Record<string, string>,
  figures: FigureRow[] = [],
): Fills {
  const attributes: Record<string, Record<string, JSONValue>> = {};
  const variables: Record<string, JSONValue> = {};
  const usage: Record<string, Record<string, number>> = {};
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
  for (const row of figures) {
    const all = parseFigure(row.key, values[figureField(row.key)] ?? "");
    for (const { address } of row.uses) {
      const figure = parseFigure(row.key, values[figureField(row.key, address)] ?? "") ?? all;
      if (figure !== undefined) usage[address] = { ...(usage[address] ?? {}), [row.key]: figure };
    }
  }
  const out: Fills = {};
  if (Object.keys(attributes).length > 0) out.attributes = attributes;
  if (Object.keys(variables).length > 0) out.variables = variables;
  if (Object.keys(usage).length > 0) out.usage = usage;
  return out;
}

/** How many values were given; one usage figure counts once however many resources take it. */
export function fillCount(fills: Fills): number {
  const attrs = Object.values(fills.attributes ?? {}).reduce(
    (n, a) => n + Object.keys(a).length,
    0,
  );
  const figures = new Set(Object.values(fills.usage ?? {}).flatMap((a) => Object.keys(a)));
  return attrs + Object.keys(fills.variables ?? {}).length + figures.size;
}
