/**
 * MOCK FIXTURE. A class suggestion worked out from the mock catalog, the same way the server
 * does it: the busiest dimension of the resource, bigger classes of the same family from the
 * listed classes and benchmarked classes of any family, utilisation from each class's
 * capacity, and cost from the mock evaluator with that class. Unknown capacity or price
 * stays null.
 */
import type { ClassOption, ClassSuggestion, GraphView, ScenarioInput } from "../api/types";
import { bandOf } from "../lenses/bands";
import { CLASS_ATTRIBUTE, CLASS_CAPACITY, CLASS_PRICE, LISTED_CLASSES } from "./catalog";
import { evaluateMock } from "./engine";

export const MOCK_TARGET = 0.7;

const AWS_SIZES: Record<string, number> = {
  nano: 0,
  micro: 1,
  small: 2,
  medium: 3,
  large: 4,
  xlarge: 5,
};

/** The class name without its size: db.r6g.large is in db.r6g. */
export function familyOf(name: string): string {
  const at = name.lastIndexOf(".");
  return at > 0 ? name.slice(0, at) : name;
}

/** Orders the sizes of one family, smallest first; null when the size is not known. */
export function rankOf(name: string): number | null {
  const size = name.slice(name.lastIndexOf(".") + 1);
  if (size in AWS_SIZES) return AWS_SIZES[size] ?? null;
  const multi = /^(\d+)xlarge$/.exec(size);
  return multi ? 4 + Number(multi[1]) : null;
}

const pct = (u: number) => `${String(Math.round(u * 100))}%`;

export function suggestMock(
  input: ScenarioInput,
  scenarioId: string,
  graph: GraphView,
  address: string,
  target = MOCK_TARGET,
): ClassSuggestion {
  const base: ClassSuggestion = {
    address,
    attribute: null,
    current_class: null,
    dimension: null,
    unit: null,
    demand_peak: null,
    current_capacity: null,
    current_util_peak: null,
    current_monthly: null,
    target,
    suggested: null,
    options: [],
    reason: null,
  };
  const resource = graph.resources.find((r) => r.address === address);
  const attribute = resource ? CLASS_ATTRIBUTE[resource.type] : undefined;
  if (!resource || !attribute) {
    return {
      ...base,
      reason: `${resource?.type ?? address} names no instance class, so it cannot be resized.`,
    };
  }
  const override = input.overrides[address]?.[attribute];
  const original = resource.attributes[attribute]?.value;
  const current = typeof override === "string" ? override : original;
  if (typeof current !== "string") {
    return { ...base, attribute, reason: `${resource.type} has no known ${attribute}.` };
  }
  const now = evaluateMock(input, scenarioId, graph);
  const dims = (now.load.resources[address]?.dimensions ?? []).filter(
    (d) => d.capacity !== null && d.utilisation !== null,
  );
  const busiest = [...dims].sort((a, b) => (b.utilisation ?? 0) - (a.utilisation ?? 0))[0];
  const withClass = { ...base, attribute, current_class: current };
  if (!busiest || busiest.capacity === null || busiest.utilisation === null) {
    return {
      ...withClass,
      reason: `No capacity figure applies to ${address}, so a bigger class cannot be compared.`,
    };
  }
  const util = busiest.utilisation;
  const capacityNow = busiest.capacity;
  const found: ClassSuggestion = {
    ...withClass,
    dimension: busiest.dimension,
    unit: busiest.unit,
    demand_peak: busiest.demand_peak,
    current_capacity: capacityNow,
    current_util_peak: util,
  };
  if (util <= target) {
    return {
      ...found,
      reason: `${busiest.dimension} is at ${pct(util)} at peak, already at or under the ${pct(target)} target.`,
    };
  }
  // The class only changes the instance price, so a class's monthly cost is the current cost
  // plus the price difference; one evaluation serves every class.
  const cost = now.estimate.resources[address];
  const monthlyNow = cost && cost.state !== "unpriced" ? cost.monthly : null;
  const priceNow = CLASS_PRICE[current];
  const priced = (cls: string): number | null => {
    const price = CLASS_PRICE[cls];
    if (monthlyNow === null || priceNow === undefined || price === undefined) return null;
    return monthlyNow + price - priceNow;
  };
  const isDb = current.startsWith("db.");
  const measured = Object.keys(CLASS_CAPACITY).filter(
    (c) => c.startsWith("db.") === isDb && CLASS_CAPACITY[c]?.[busiest.dimension],
  );
  const family = familyOf(current);
  const listed = (LISTED_CLASSES[resource.type] ?? []).filter((c) => familyOf(c) === family);
  const names = [...new Set([...listed, ...measured])].filter((c) => c !== current).sort();
  const rank = rankOf(current);
  const known: ClassOption[] = [];
  const unknown: [number, ClassOption][] = [];
  for (const name of names) {
    const entry = CLASS_CAPACITY[name]?.[busiest.dimension];
    const monthly = priced(name);
    const delta = monthly !== null && monthlyNow !== null ? monthly - monthlyNow : null;
    if (!entry) {
      const r = rankOf(name);
      if (!listed.includes(name) || rank === null || r === null || r <= rank) continue;
      unknown.push([
        r,
        {
          instance_class: name,
          capacity: null,
          util_peak: null,
          band: "not_assessable",
          meets_target: false,
          benchmark_id: null,
          monthly,
          delta,
          reason: `capacity unknown: no benchmark for ${name} on ${busiest.dimension}`,
        },
      ]);
      continue;
    }
    if (entry.capacity <= capacityNow) continue;
    const u = busiest.demand_peak / entry.capacity;
    known.push({
      instance_class: name,
      capacity: entry.capacity,
      util_peak: u,
      band: bandOf(u),
      meets_target: u <= target,
      benchmark_id: entry.benchmark.id,
      monthly,
      delta,
      reason: monthly === null ? "price unknown: no price for this class" : null,
    });
  }
  known.sort((a, b) => (a.capacity ?? 0) - (b.capacity ?? 0));
  unknown.sort((a, b) => a[0] - b[0]);
  const fits = known.filter((o) => o.meets_target);
  const suggested =
    [...fits].sort(
      (a, b) =>
        Number(a.monthly === null) - Number(b.monthly === null) ||
        (a.monthly ?? 0) - (b.monthly ?? 0) ||
        (a.capacity ?? 0) - (b.capacity ?? 0),
    )[0] ?? null;
  let reason: string | null = null;
  if (!names.length) {
    reason = `No other ${attribute} for ${resource.type} is in the price list or the benchmarks.`;
  } else if (!suggested && !known.length) {
    reason = `No benchmark or published size gives the ${busiest.dimension} capacity of a bigger ${attribute}, so none is suggested.`;
  } else if (!suggested) {
    const largest = known[known.length - 1];
    reason = `No ${attribute} with a known capacity brings ${busiest.dimension} under ${pct(target)}; the largest, ${largest?.instance_class ?? ""}, reaches ${pct(largest?.util_peak ?? 0)}.`;
  }
  return {
    ...found,
    current_monthly: monthlyNow,
    suggested,
    options: [...known, ...unknown.map(([, o]) => o)].slice(0, 8),
    reason,
  };
}
