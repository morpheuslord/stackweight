import type { Evaluation, GraphView } from "../api/types";
import { CLASS_ATTRIBUTES } from "../diagram/classes";
import { trafficByResource } from "../diagram/loadflow";
import { serviceTag } from "../diagram/tag";
import { money, percent } from "../format";
import { saturates } from "./bottlenecks";
import { closeness, perSecond } from "./load";
import { partsOf, peakWords } from "../scaling";
import { clause, dimensionName, kindOf, limitReason, placeOf, refTo } from "./names";
import { plural, type Sentence } from "./text";

/**
 * One resource in a few plain sentences: what and where it is, how busy it gets at peak and
 * whether it is a bottleneck, and what it costs. Empty when the address is not a resource.
 */
export function resourceSummary(
  view: GraphView,
  evaluation: Evaluation,
  address: string,
): Sentence[] {
  const r = view.resources.find((x) => x.address === address);
  if (!r) return [];
  const out: Sentence[] = [];
  const cls = CLASS_ATTRIBUTES[r.type];
  const clsValue = cls ? r.attributes[cls]?.value : null;
  const tag = serviceTag(r.type);
  const what = [tag, typeof clsValue === "string" ? clsValue : null].filter(Boolean).join(", ");
  out.push([
    `A ${kindOf(r.type)}${what ? ` (${what})` : ""} ${placeOf(view, r)}.`,
    r.derived ? " Stackweight adds it from " : "",
    ...(r.derived ? [refTo(view, r.derived.parent), "'s settings."] : []),
  ]);

  const load = evaluation.load.resources[address];
  const pf = evaluation.load.peak_factor || 1;
  const traffic = trafficByResource(evaluation.load).get(address);
  if (!load || !load.dimensions.length) {
    out.push([r.free ? "It carries no load of its own." : "No load reaches it in this scenario."]);
  } else if (load.peak_utilisation === null) {
    const why = load.dimensions.find((d) => d.reason)?.reason;
    out.push([
      traffic ? `It handles about ${perSecond(traffic * pf)} at peak. ` : "",
      "How close it is to a limit is not known",
      why ? `: ${clause(limitReason(r.type, why))}.` : ".",
    ]);
  } else {
    const u = load.peak_utilisation;
    const scaled = peakWords(partsOf(evaluation.scaling, null, evaluation.load).get(address));
    const dim = [...load.dimensions].sort(
      (a, b) => (b.utilisation ?? -1) - (a.utilisation ?? -1),
    )[0];
    out.push([
      `At peak it runs at ${percent(u)} of its capacity`,
      dim ? ` for ${dimensionName(dim.dimension)}` : "",
      `, ${closeness(u)}.`,
      scaled ? ` That is ${scaled}.` : "",
    ]);
    const rank = evaluation.load.bottlenecks.findIndex((b) => b.address === address);
    const b = evaluation.load.bottlenecks[rank];
    if (b && rank === 0) out.push([`It is the first bottleneck. ${saturates(b)}.`]);
    else if (b && (b.utilisation === null || b.utilisation > 0.9))
      out.push([`It is bottleneck number ${String(b.rank)}. ${saturates(b)}.`]);
  }

  if (r.derived) {
    out.push(["Its cost is counted in ", refTo(view, r.derived.parent), "."]);
    return out;
  }
  const cost = evaluation.estimate.resources[address];
  const missing = evaluation.estimate.unpriced_notes.filter((n) => n.address === address);
  if (!cost) return out;
  if (cost.state === "excluded")
    out.push(["It is switched off in this scenario, so it costs nothing."]);
  else if (cost.state === "free") out.push(["It is free."]);
  else if (cost.state === "unpriced" && cost.monthly <= 0)
    out.push(["Its cost is unknown", missing[0] ? `: ${clause(missing[0].message)}.` : "."]);
  else {
    out.push([
      `It costs ${missing.length ? "at least " : "about "}${money(cost.monthly)} a month`,
      cost.state === "priced_with_assumptions" ? ", with some usage assumed" : "",
      ".",
      missing.length
        ? ` ${plural(missing.length, "part")} ${missing.length === 1 ? "has" : "have"} no price: ${clause(missing[0]?.message ?? "")}.`
        : "",
    ]);
  }
  return out;
}
