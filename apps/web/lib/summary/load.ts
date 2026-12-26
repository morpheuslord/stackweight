import type { Evaluation, GraphView } from "../api/types";
import { entryDriverOf, trafficShares } from "../diagram/loadflow";
import { count, percent } from "../format";
import { dimensionName, humanise, limitReason, named, subject } from "./names";
import { listOf, plural, type Point, type Sentence, type Summary } from "./text";

/** Counted operations, the traffic people think of as requests. */
const COUNTED = "ops/s";
/** Most resources a list names before it says "and N more". */
const TOP = 5;

/** How close a utilisation is to the limit, in words. */
export function closeness(u: number): string {
  if (u > 1) return "over its capacity";
  if (u >= 0.9) return "at its limit";
  if (u >= 0.6) return "getting close to its limit";
  return "has room to spare";
}

/** "2,000 a second". */
export function perSecond(n: number): string {
  return `${count(n)} a second`;
}

/**
 * The Load view in words: where traffic enters per driver, how much the stack handles at peak,
 * the busiest resources and how close each is to its capacity, and what has no capacity figure.
 */
export function loadSummary(view: GraphView, evaluation: Evaluation): Summary {
  const { load } = evaluation;
  const pf = load.peak_factor || 1;
  const entering = load.hops.filter((h) => h.source === "internet" && h.unit === COUNTED);
  const totalIn = entering.reduce((s, h) => s + h.per_second, 0);
  const traffic = trafficShares(view, load);
  const known = new Set(view.resources.map((r) => r.address));
  const sections: Summary["sections"] = [];

  if (!entering.length && !Object.keys(load.resources).length) {
    return {
      title: "Load",
      lead: [
        "No traffic reaches this stack yet. Add a load definition, or set the drivers, to see where requests go and how busy each part gets.",
      ],
      sections: [],
      details: [],
    };
  }

  const lead: Sentence = totalIn
    ? [
        `At peak (${count(pf)}× the average) about ${count(totalIn * pf)} requests a second enter the stack, `,
        `${perSecond(totalIn)} on average.`,
      ]
    : [
        `Traffic at peak is ${count(pf)}× the average. The load definition does not say where it enters the stack.`,
      ];

  // Where traffic enters, per driver.
  const driverOf = entryDriverOf(load);
  const byDriver = new Map<string, Map<string, number>>();
  for (const h of entering) {
    for (const [action, n] of Object.entries(h.by_action)) {
      const d = driverOf(action);
      const at = byDriver.get(d) ?? new Map<string, number>();
      at.set(h.target, (at.get(h.target) ?? 0) + n);
      byDriver.set(d, at);
    }
  }
  const enters: Point[] = [...byDriver.entries()]
    .map(([d, at]) => ({ d, at, total: [...at.values()].reduce((s, n) => s + n, 0) }))
    .sort((a, b) => b.total - a.total || a.d.localeCompare(b.d))
    .map(({ d, at, total }) => {
      const doors = [...at.entries()]
        .sort((a, b) => b[1] - a[1])
        .map(([target]) => (known.has(target) ? named(view, target) : [humanise(target)]));
      return {
        text: [
          `${humanise(d)}: ${perSecond(total * pf)} at peak, coming in through `,
          ...listOf(doors),
          ".",
        ],
      };
    });
  if (enters.length) sections.push({ title: "Where traffic comes in", points: enters });

  // Busiest resources against their capacity.
  const assessed = Object.values(load.resources)
    .filter((r) => r.peak_utilisation !== null && known.has(r.address))
    .sort((a, b) => (b.peak_utilisation ?? 0) - (a.peak_utilisation ?? 0));
  const busiest: Point[] = assessed.slice(0, TOP).map((r) => {
    const u = r.peak_utilisation ?? 0;
    const dim = [...r.dimensions].sort((a, b) => (b.utilisation ?? -1) - (a.utilisation ?? -1))[0];
    return {
      tone: u > 0.9 ? "error" : u >= 0.6 ? "warn" : "plain",
      text: [
        ...subject(view, r.address),
        ` ${u > 1 ? "is at" : "runs at"} ${percent(u)} of its capacity at peak`,
        dim ? ` (${dimensionName(dim.dimension)})` : "",
        `, ${closeness(u)}.`,
      ],
    };
  });
  if (assessed.length > TOP)
    busiest.push({
      text: [
        `${plural(assessed.length - TOP, "more resource")} with a capacity figure ${assessed.length - TOP === 1 ? "is" : "are"} less busy.`,
      ],
    });
  if (busiest.length) sections.push({ title: "Busiest parts at peak", points: busiest });

  // Carries traffic but nothing says how much it can take.
  const unknown = Object.values(load.resources).filter(
    (r) => r.peak_utilisation === null && known.has(r.address),
  );
  if (unknown.length) {
    const points: Point[] = unknown.map((r) => {
      const why = r.dimensions.find((d) => d.reason)?.reason;
      const type = view.resources.find((x) => x.address === r.address)?.type ?? "";
      const own = traffic.get(r.address);
      return {
        text: [
          ...subject(view, r.address),
          // The share is the figure the map prints on it, so say what it is a share of.
          own
            ? ` handles about ${perSecond(own.rate * pf)} at peak, ${own.percent} of the stack's traffic`
            : " carries traffic",
          why ? `. ${limitReason(type, why)}.` : ". No capacity figure is known for it.",
        ],
      };
    });
    sections.push({ title: "No capacity figure", points });
  }

  return {
    title: "Load",
    lead,
    sections,
    details: [
      {
        caption: "Load at peak, by resource",
        headers: ["Resource", "Dimension", "Peak demand", "Capacity", "Load"],
        rows: Object.values(load.resources)
          .filter((r) => known.has(r.address))
          .flatMap((r) =>
            r.dimensions.map((d) => [
              r.address,
              d.dimension,
              `${count(d.demand_peak)} ${d.unit}`,
              d.capacity === null ? "unknown" : `${count(d.capacity)} ${d.unit}`,
              percent(d.utilisation),
            ]),
          ),
      },
    ],
  };
}
