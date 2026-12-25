import type { DiffLine } from "../api/types";

/** Longest line list the exact comparison takes on; longer ones compare as removed and added. */
const MAX_LINES = 2000;

/**
 * The lines that differ between two texts, in order (longest common subsequence). Unchanged
 * lines are left out, or kept with `context`.
 */
export function lineDiff(before: string, after: string, context = false): DiffLine[] {
  const a = before.split("\n");
  const b = after.split("\n");
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let enda = a.length;
  let endb = b.length;
  while (enda > start && endb > start && a[enda - 1] === b[endb - 1]) {
    enda--;
    endb--;
  }
  const same = (lines: string[]): DiffLine[] =>
    context ? lines.map((text) => ({ op: " ", text })) : [];
  return [
    ...same(a.slice(0, start)),
    ...middle(a.slice(start, enda), b.slice(start, endb)).filter((l) => context || l.op !== " "),
    ...same(a.slice(enda)),
  ];
}

function middle(a: string[], b: string[]): DiffLine[] {
  if (a.length > MAX_LINES || b.length > MAX_LINES)
    return [
      ...a.map((text): DiffLine => ({ op: "-", text })),
      ...b.map((text): DiffLine => ({ op: "+", text })),
    ];
  const width = b.length + 1;
  const common = new Uint16Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      common[i * width + j] =
        a[i] === b[j]
          ? (common[(i + 1) * width + j + 1] ?? 0) + 1
          : Math.max(common[(i + 1) * width + j] ?? 0, common[i * width + j + 1] ?? 0);
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      out.push({ op: " ", text: a[i] ?? "" });
      i++;
      j++;
    } else if (
      j >= b.length ||
      (i < a.length && (common[(i + 1) * width + j] ?? 0) >= (common[i * width + j + 1] ?? 0))
    ) {
      out.push({ op: "-", text: a[i] ?? "" });
      i++;
    } else {
      out.push({ op: "+", text: b[j] ?? "" });
      j++;
    }
  }
  return out;
}
