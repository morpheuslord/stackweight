import { FREE_ALLOWANCE_COMPONENT } from "../api/types";
import type { Evaluation, GraphView, UnpricedNote } from "../api/types";
import { dataSize, money, percent } from "../format";
import { providerLabel } from "../providers";
import { clause, humanise, named } from "./names";
import {
  leftOutNames,
  listOf,
  plain,
  plural,
  type Point,
  type Sentence,
  type Summary,
} from "./text";

const TOP = 5;

/** How the summary names each viewer geography. */
const GEOGRAPHY: Record<string, string> = {
  united_states: "the United States",
  canada: "Canada",
  europe: "Europe",
  india: "India",
  japan: "Japan",
  australia: "Australia",
  asia_pacific: "the rest of Asia Pacific",
  middle_east: "the Middle East",
  south_africa: "Africa",
  south_america: "South America",
};

/** Groups unpriced notes by their sentence, so one reason names every resource it covers. */
function byReason(
  notes: UnpricedNote[],
): { message: string; addresses: string[]; keys: string[] }[] {
  const out = new Map<string, { message: string; addresses: string[]; keys: string[] }>();
  for (const n of notes) {
    const key = n.code === "usage_not_set" ? `${n.code}:${n.address}` : n.message;
    const g = out.get(key) ?? { message: n.message, addresses: [], keys: [] };
    if (!g.addresses.includes(n.address)) g.addresses.push(n.address);
    for (const k of n.usage_keys) if (!g.keys.includes(k)) g.keys.push(k);
    out.set(key, g);
  }
  return [...out.values()];
}

/**
 * The Cost view in words: the monthly total and its range, the biggest items, the costs that
 * are easy to miss, and what has no price and why.
 */
export function costSummary(view: GraphView, evaluation: Evaluation): Summary {
  const est = evaluation.estimate;
  const unpriced = est.coverage.unpriced;
  const partly = est.coverage.partly_priced;
  const guessed = est.worked_out;
  const total = est.total_monthly;
  const known = new Set(view.resources.map((r) => r.address));
  const sections: Summary["sections"] = [];

  const allowances = est.line_items.filter(
    (i) => i.component_id === FREE_ALLOWANCE_COMPONENT && i.monthly !== null && i.monthly < 0,
  );
  const allowed = -allowances.reduce((s, i) => s + (i.monthly ?? 0), 0);
  const lost = est.coverage.left_out.reduce((n, x) => n + x.count, 0);
  const leftOut =
    lost > 0
      ? ` The code asks for more that is not in the total: ${leftOutNames(est.coverage.left_out)}.`
      : "";
  const range = est.range.high - est.range.low > 1;
  const lead: Sentence =
    unpriced + lost > 0 && total <= 0
      ? [
          "The monthly cost is unknown: nothing is priced yet",
          unpriced > 0 ? ` (${plural(unpriced, "resource")} without a price).` : ".",
          leftOut,
        ]
      : [
          unpriced + partly + lost > 0 ? "At least " : "About ",
          `${money(total)} a month`,
          range
            ? `, between ${money(est.range.low)} and ${money(est.range.high)} depending on usage`
            : "",
          ".",
          guessed && guessed.high >= 1
            ? ` ${money(guessed.total)} of it rests on usage that nobody gave, worked out from the stack: between ${money(guessed.low)} and ${money(guessed.high)}.`
            : "",
          allowed > 0 ? ` That is after ${money(allowed)} of free allowances.` : "",
          unpriced > 0
            ? ` ${plural(unpriced, "resource")} ${unpriced === 1 ? "has" : "have"} no price yet, so the real total is higher.`
            : "",
          partly > 0
            ? ` ${plural(partly, "resource")} ${partly === 1 ? "has" : "have"} a charge without a price.`
            : "",
          leftOut,
        ];

  const providers = Object.entries(est.totals_by_provider).filter(([, v]) => v > 0);
  if (providers.length > 1) {
    sections.push({
      title: "By provider",
      points: providers
        .sort((a, b) => b[1] - a[1])
        .map(([p, v]) => ({
          text: [`${providerLabel(p)}: ${money(v)} a month (${percent(total ? v / total : 0)}).`],
        })),
    });
  }

  const between = evaluation.load.platforms;
  if (between.length) {
    const sum = between.reduce((s, p) => s + p.monthly, 0);
    const known = between.every((p) => !p.unpriced);
    sections.push({
      title: `Data between platforms, ${known ? "" : "at least "}${money(sum, { cents: sum < 100 })} a month`,
      points: [...between]
        .sort((a, b) => b.monthly - a.monthly)
        .map((p) => ({
          text: [
            `${providerLabel(p.source)} to ${providerLabel(p.target)}: `,
            `${dataSize(p.bytes_per_month)} a month, `,
            p.unpriced && p.monthly === 0
              ? "no price yet"
              : p.monthly === 0
                ? "not charged"
                : `${p.unpriced ? "at least " : ""}${money(p.monthly, { cents: p.monthly < 100 })}`,
            ".",
          ],
        })),
    });
  }

  const items = Object.entries(est.resources)
    .filter(([a, c]) => known.has(a) && c.monthly > 0)
    .sort((a, b) => b[1].monthly - a[1].monthly);
  const biggest: Point[] = items.slice(0, TOP).map(([a, c]) => ({
    text: [
      ...named(view, a),
      `: ${money(c.monthly)} a month`,
      total > 0 ? `, ${percent(c.monthly / total)} of the total` : "",
      c.state === "priced_with_assumptions" ? ", priced with some assumed values" : "",
      c.state === "unpriced" ? ", with a part not priced" : "",
      ".",
    ],
  }));
  if (items.length > TOP) {
    const rest = items.slice(TOP).reduce((s, [, c]) => s + c.monthly, 0);
    biggest.push({
      text: [`The other ${plural(items.length - TOP, "resource")} add ${money(rest)} a month.`],
    });
  }
  if (biggest.length) sections.push({ title: "Biggest costs", points: biggest });

  const hidden = est.hidden;
  if (hidden.length) {
    const sum = hidden.reduce((s, h) => s + (h.included_in ? 0 : (h.monthly ?? 0)), 0);
    sections.push({
      title: `Costs that are easy to miss${sum > 0 ? `, ${money(sum)} a month` : ""}`,
      points: hidden.map((h) => ({
        text: [
          `${h.title}: `,
          h.included_in
            ? "already counted inside another resource's price"
            : h.monthly === null
              ? "no price yet"
              : `${money(h.monthly)} a month`,
          h.detail ? ` (${h.detail.replace(/\.$/, "")}).` : ".",
        ],
      })),
    });
  }

  if (allowances.length) {
    sections.push({
      title: `Free allowances, ${money(allowed)} a month off`,
      points: [
        ...allowances.map((i) => ({
          text: [`${i.description}: ${money(-(i.monthly ?? 0), { cents: true })} off.`],
        })),
        {
          text: [
            "Every account gets these free each month, so the total takes each off once. Turn them off in the project settings if the account already uses them elsewhere.",
          ],
        },
      ],
    });
  }

  const pooled = est.line_items.filter((i) => i.tier_pool);
  if (pooled.length) {
    sections.push({
      title: "Volume tiers",
      points: [
        {
          text: [
            `${plural(pooled.length, "line item")} share volume tiers with others on the same price: the tiers run once on their total, as the provider bills them, so the price per unit falls as use grows.`,
          ],
        },
      ],
    });
  }
  const offers = est.alternatives.filter((a) => known.has(a.address));
  if (offers.length) {
    const saved = offers.reduce((s, a) => s + a.saving, 0);
    sections.push({
      title: `Cheaper ways to pay, up to ${money(saved)} a month less`,
      points: offers.map((a) => ({
        text: [
          `${a.title} for `,
          ...named(view, a.address),
          `: ${money(a.monthly)} a month instead of ${money(a.replaces)}, saving ${money(a.saving)}. `,
          a.explanation,
          " Not in the total above.",
        ],
      })),
    });
  }

  const assumes: Point[] = [
    {
      text: [
        est.month > 1
          ? `Month ${String(est.month)} of the stack: stored data is what it held at the start plus the growth up to the middle of the month.`
          : "Month 1 of the stack: stored data is what it holds at the start plus half a month of growth, the month's average. Later months cost more where data is kept.",
      ],
    },
  ];
  const viewers = Object.entries(est.viewers ?? {})
    .filter(([, v]) => v > 0)
    .sort((a, b) => b[1] - a[1]);
  assumes.push({
    text: viewers.length
      ? [
          "Users: ",
          plain(listOf(viewers.map(([g, v]) => [`${percent(v)} in ${GEOGRAPHY[g] ?? g}`]))),
          ". The CDN prices each place at its own rates.",
        ]
      : ["Users are near the stack's region, so the CDN is priced at that region's rates."],
  });
  sections.push({ title: "What this price assumes", points: assumes });

  const reasons = byReason(est.unpriced_notes.filter((n) => known.has(n.address)));
  if (reasons.length) {
    sections.push({
      title: "Not priced, and why",
      points: reasons.map((g) => ({
        tone: "warn" as const,
        text: [
          ...listOf(g.addresses.map((a) => named(view, a))),
          `: ${clause(g.message)}`,
          g.keys.length && !g.message.includes(humanise(g.keys[0] ?? ""))
            ? ` (set ${plain(listOf(g.keys.map((k) => [humanise(k)])))})`
            : "",
          ".",
        ],
      })),
    });
  }

  const c = est.coverage;
  const covered = c.priced + c.priced_with_assumptions + c.free;
  sections.push({
    title: "How complete the price is",
    points: [
      {
        text: [
          `${String(covered)} of ${plural(c.total - c.excluded, "resource")} ${covered === 1 ? "is" : "are"} priced or free`,
          c.free ? ` (${String(c.free)} free)` : "",
          c.priced_with_assumptions
            ? `; ${String(c.priced_with_assumptions)} use assumed values for usage you have not set`
            : "",
          c.charges_without_price
            ? `; ${plural(c.charges_without_price, "charge")} of them without a price, not in the total`
            : "",
          c.excluded ? `; ${String(c.excluded)} switched off in this scenario` : "",
          ".",
        ],
      },
    ],
  });

  return {
    title: "Cost",
    lead,
    sections,
    details: [
      {
        caption: "Line items",
        headers: ["Resource", "Item", "Monthly", "State"],
        rows: est.line_items.map((i) => [
          i.address,
          i.description,
          i.monthly === null ? "not priced" : money(i.monthly, { cents: true }),
          humanise(i.state),
        ]),
      },
    ],
  };
}
