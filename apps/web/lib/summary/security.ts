import type { GraphView } from "../api/types";
import { ACTION_HEAD, ACTIONS } from "../security-map";
import { linked } from "./access";
import { plural, type Point, type Summary } from "./text";

/** Most problems one list names before it says how many more there are. */
const TOP = 6;

/** The Security view in words: what to do about the running cloud, the most pressing first. */
export function securitySummary(view: GraphView): Summary {
  const map = view.security;
  if (!map)
    return {
      title: "Security",
      lead: ["The running cloud was not read yet."],
      sections: [],
      details: [],
    };
  const { counts } = map;
  return {
    title: "Security",
    lead: [
      `${String(counts.running)} of ${plural(counts.in_code, "resource")} found running, `,
      `${String(counts.open)} open to the internet.`,
      ...(map.problems.length ? [] : [" As far as it was read, the cloud is as the code says."]),
    ],
    sections: [
      ...ACTIONS.filter((a) => a !== "fine").flatMap((action) => {
        const rows = map.problems.filter((p) => p.action === action);
        if (!rows.length) return [];
        const points: Point[] = rows.slice(0, TOP).map((p) => ({ text: linked(view, p.title) }));
        if (rows.length > TOP)
          points.push({ text: [`${plural(rows.length - TOP, "more problem")}.`] });
        return [{ title: ACTION_HEAD[action], points }];
      }),
      ...(map.gaps.length
        ? [{ title: "Not looked at", points: map.gaps.map((g): Point => ({ text: [g] })) }]
        : []),
    ],
    details: [],
  };
}
