import type { Bottleneck, ClassSuggestion, Evaluation, GraphView } from "../api/types";
import { count, money, percent, signedMoney } from "../format";
import { clause, dimensionName, refTo, subject } from "./names";
import type { Point, Sentence, Summary } from "./text";

/** Most bottlenecks after the first that the summary names. */
const NEXT = 3;

/** "0.48×", "1.4×". */
function times(scale: number): string {
  return `${count(scale)}×`;
}

/** When the resource fills up, against today's load, as a sentence without its full stop. */
export function saturates(b: Bottleneck): string {
  const users =
    b.saturation_driver_value !== null ? ` (about ${count(b.saturation_driver_value)} users)` : "";
  if (b.utilisation === null) return "It has no capacity for this at all, so any load is too much";
  if (b.saturation_scale === null) return "It does not fill up within the range of load tried";
  if (b.saturation_scale < 1)
    return `It is already past its limit: it fills up at ${times(b.saturation_scale)} today's load${users}`;
  if (b.saturation_scale < 1.0001) return `It fills up at today's load${users}`;
  return `It fills up when load grows to ${times(b.saturation_scale)} today's${users}`;
}

/** The plain change that usually helps, by what runs out. */
export function remedy(dimension: string): string {
  const d = dimension.toLowerCase();
  if (/write|put|insert/.test(d))
    return "a bigger class, batching writes, or a queue in front to smooth them out";
  if (/conn/.test(d)) return "a connection pool, or a bigger class that allows more connections";
  if (/read|get|select|quer/.test(d)) return "a cache in front, read replicas, or a bigger class";
  if (/req|call|invoc/.test(d))
    return "more instances sharing the traffic, or a bigger instance size";
  if (/cpu/.test(d)) return "a bigger class with more CPU, or more instances sharing the work";
  if (/mem|ram/.test(d)) return "a class with more memory";
  if (/throughput|byte|b\/s|bandwidth|egress/.test(d))
    return "a bigger size, or spreading the traffic over more of them";
  if (/stor|disk|iops/.test(d)) return "more storage or provisioned IOPS";
  return "a bigger size, or more of them sharing the load";
}

/** What a class suggestion says, as one sentence; null when it has nothing to say. */
export function suggestionText(view: GraphView, s: ClassSuggestion): Sentence | null {
  const who = refTo(view, s.address);
  const opt = s.suggested;
  if (opt) {
    return [
      "Moving ",
      who,
      s.current_class ? ` from ${s.current_class}` : "",
      ` to ${opt.instance_class}`,
      opt.util_peak !== null
        ? ` brings it to ${percent(opt.util_peak)} at peak`
        : " gives it more room",
      opt.delta !== null
        ? `, ${signedMoney(opt.delta)} a month`
        : opt.monthly !== null
          ? `, ${money(opt.monthly)} a month in all`
          : "",
      ".",
    ];
  }
  if (s.reason) return ["No bigger class of ", who, ` fixes it: ${clause(s.reason)}.`];
  return null;
}

/**
 * The Bottlenecks view in words: what runs out first and at what load, what comes next, and
 * the change that would help (the API's bigger-class suggestion where there is one).
 */
export function bottleneckSummary(
  view: GraphView,
  evaluation: Evaluation,
  suggestion: ClassSuggestion | null = null,
): Summary {
  const known = new Set(view.resources.map((r) => r.address));
  const derivedOf = new Map(
    view.resources.filter((r) => r.derived).map((r) => [r.address, r.derived?.parent ?? ""]),
  );
  const seen = new Set<string>();
  const list: Bottleneck[] = [];
  for (const b of evaluation.load.bottlenecks) {
    if (!known.has(b.address) || seen.has(b.address)) continue;
    seen.add(b.address);
    // A standby or per-zone copy fills up with its parent; the parent stands for both.
    const parent = derivedOf.get(b.address);
    if (parent && seen.has(parent)) continue;
    list.push(b);
  }
  const [first, ...rest] = list;
  if (!first) {
    return {
      title: "Bottlenecks",
      lead: [
        "Nothing to rank: no resource with a capacity figure gets any load, so nothing is known to run out.",
      ],
      sections: [],
      details: [],
    };
  }

  const over = first.utilisation === null || first.utilisation > 1;
  const lead: Sentence = [
    ...subject(view, first.address),
    ` runs out of ${dimensionName(first.dimension)} first`,
    first.utilisation !== null ? ` (${percent(first.utilisation)} at peak)` : "",
    `. ${saturates(first)}.`,
  ];

  const sections: Summary["sections"] = [];
  const help: Point[] = [];
  const said = suggestion?.address === first.address ? suggestionText(view, suggestion) : null;
  if (said) help.push({ text: said });
  help.push({
    text: [said ? "Other options: " : "What usually helps: ", remedy(first.dimension), "."],
  });
  sections.push({ title: over ? "What would fix it" : "What would help", points: help });

  if (rest.length) {
    sections.push({
      title: "What runs out next",
      points: rest.slice(0, NEXT).map((b) => ({
        tone: b.utilisation === null || b.utilisation > 0.9 ? "error" : "plain",
        text: [
          ...subject(view, b.address),
          `, on ${dimensionName(b.dimension)}`,
          b.utilisation !== null ? ` (${percent(b.utilisation)} at peak)` : "",
          `. ${saturates(b)}.`,
        ],
      })),
    });
  }

  return {
    title: "Bottlenecks",
    lead,
    sections,
    details: [
      {
        caption: "Bottlenecks in order",
        headers: ["Rank", "Resource", "Dimension", "Load at peak", "Fills at"],
        rows: evaluation.load.bottlenecks.map((b) => [
          String(b.rank),
          b.address,
          b.dimension,
          percent(b.utilisation),
          b.saturation_scale === null ? "not in range" : times(b.saturation_scale),
        ]),
      },
    ],
  };
}
