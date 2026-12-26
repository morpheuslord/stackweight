/**
 * Plain-language text for the inspector's summaries. A sentence is a list of parts: plain
 * strings, and references to a resource the reader can jump to. Pure and deterministic.
 */

/** A resource named in a sentence; the inspector draws it as a button that selects it. */
export interface Ref {
  ref: string;
  text: string;
}

export type Part = string | Ref;
export type Sentence = Part[];

/** How a point reads: a plain fact, or one that needs attention (colour only for meaning). */
export type Tone = "plain" | "warn" | "error";

export interface Point {
  text: Sentence;
  tone?: Tone;
}

/** Raw figures behind a summary, shown in a table behind an expander. */
export interface Details {
  caption: string;
  headers: string[];
  rows: string[][];
}

/** One view's summary: a lead sentence, then grouped points, then the raw figures. */
export interface Summary {
  title: string;
  lead: Sentence;
  sections: { title: string; points: Point[] }[];
  details: Details[];
}

/** The sentence as one string (for tests, titles and screen-reader labels). */
export function plain(s: Sentence): string {
  return s.map((p) => (typeof p === "string" ? p : p.text)).join("");
}

/** "a", "a and b", "a, b and c", with sentence parts kept intact. */
export function listOf(items: Sentence[], last = "and"): Sentence {
  const out: Sentence = [];
  items.forEach((item, i) => {
    if (i > 0) out.push(i === items.length - 1 ? ` ${last} ` : ", ");
    out.push(...item);
  });
  return out;
}

/** "1 resource", "3 resources". */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

/** Capitalises the first letter of the first string part. */
export function capitalise(s: Sentence): Sentence {
  const [head, ...rest] = s;
  if (typeof head === "string" && head)
    return [head.charAt(0).toUpperCase() + head.slice(1), ...rest];
  if (head && typeof head !== "string") return [head, ...rest];
  return s;
}

/** What a total leaves out, each by its name: "module network and 3 × digitalocean_droplet". */
export function leftOutNames(items: { what: string; count: number }[]): string {
  return plain(listOf(items.map((x) => [x.count > 1 ? `${String(x.count)} × ${x.what}` : x.what])));
}
