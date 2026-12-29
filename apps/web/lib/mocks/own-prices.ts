/** Prices that people entered, in memory for mock mode, and what they do to an estimate. */
import type {
  Evaluation,
  GraphView,
  LineItem,
  OwnPrice,
  OwnPriceIn,
  OwnPriceUsed,
} from "../api/types";
import { OWN_PRICE_COMPONENT } from "../api/types";
import { ownPriceFor } from "../own-prices";

/** The project whose scan the mock graph is. */
const GRAPH_PROJECT = "prj_7f3a";
const MONTH_HOURS = 730;

const SEED: Record<string, OwnPrice[]> = {
  prj_ops1: [
    {
      id: "own_1",
      type: "aws_mskconnect_connector",
      component: null,
      region: "ap-south-1",
      amount: "42500",
      unit: "month",
      per: "1",
      currency: "INR",
      usd_rate: "85",
      note: "Quote of our reseller, 12 December",
      replaces: false,
      entered_by: "priya@atlas.example",
      entered_on: "2026-12-14",
    },
  ],
};

let kept = new Map<string, OwnPrice[]>(Object.entries(structuredClone(SEED)));
let next = 2;

export const mockOwnPrices = (projectId: string): OwnPrice[] => kept.get(projectId) ?? [];

export const mockOwnPriceProjects = (): string[] => [...kept.keys()];

export function setMockOwnPrices(projectId: string, prices: OwnPrice[]): void {
  kept.set(projectId, prices);
}

export const nextOwnPriceId = (): string => `own_${String(next++)}`;

/** Back to the start, for tests. */
export function resetMockOwnPrices(): void {
  kept = new Map(Object.entries(structuredClone(SEED)));
  next = 2;
}

/** US dollars for one unit. */
const usdPerUnit = (p: OwnPriceIn): number =>
  Number(p.amount) / Number(p.per) / (p.usd_rate ? Number(p.usd_rate) : 1);

/** US dollars a month for a quantity, or for one of it by the hour or month without one. */
const monthlyOf = (p: OwnPriceIn, quantity: number | null): number =>
  usdPerUnit(p) * (quantity ?? (p.unit === "hour" ? MONTH_HOURS : 1));

const used = (p: OwnPrice, instead: boolean): OwnPriceUsed => ({
  amount: p.amount,
  currency: p.currency,
  unit: p.unit,
  per: p.per,
  note: p.note,
  entered_by: p.entered_by,
  entered_on: p.entered_on,
  instead_of_pulled: instead,
});

/** The line with the own price, which fills a gap, or wins when its person said so. */
function priced(line: LineItem, own: OwnPrice | undefined): LineItem {
  if (!own || (line.monthly === null ? line.category === "hidden" : !own.replaces)) return line;
  return {
    ...line,
    unit_price: usdPerUnit(own),
    monthly: monthlyOf(own, line.quantity),
    sku: null,
    snapshot_id: null,
    state: "priced",
    reason: null,
    why: null,
    worked_out: null,
    own_price: used(own, line.monthly !== null),
  };
}

/** The evaluation with the project's own prices in it, as the server works it out. */
export function withOwnPrices(evaluation: Evaluation, graph: GraphView): Evaluation {
  const prices = mockOwnPrices(GRAPH_PROJECT);
  if (!prices.length) return evaluation;
  const estimate = structuredClone(evaluation.estimate);
  const lines = estimate.line_items;
  const before = lines.reduce((sum, l) => sum + (l.monthly ?? 0), 0);
  for (const r of graph.resources) {
    const cost = estimate.resources[r.address];
    if (r.derived || r.free || !cost || cost.state === "excluded") continue;
    const region = r.placement.region.value;
    const own = (component: string | null) =>
      ownPriceFor(prices, r.type, component, typeof region === "string" ? region : null);
    const whole = own(null);
    if (whole && !lines.some((l) => l.address === r.address))
      lines.push({
        address: r.address,
        component_id: OWN_PRICE_COMPONENT,
        description: "Whole resource",
        quantity: 1,
        unit: whole.unit,
        unit_price: usdPerUnit(whole),
        monthly: monthlyOf(whole, null),
        category: "fixed",
        sku: null,
        snapshot_id: null,
        sources: {},
        rule_id: null,
        state: "priced",
        reason: null,
        why: null,
        own_price: used(whole, false),
      });
    lines.forEach((line, i) => {
      if (line.address === r.address) lines[i] = priced(line, own(line.component_id));
    });
    const mine = lines.filter((l) => l.address === r.address);
    if (!mine.some((l) => l.own_price)) continue;
    const gap = mine.find((l) => l.monthly === null);
    const state = gap ? cost.state : cost.state === "unpriced" ? "priced" : cost.state;
    if (state !== cost.state) {
      estimate.coverage.unpriced -= 1;
      estimate.coverage.priced += 1;
    }
    estimate.resources[r.address] = {
      state,
      monthly: mine.reduce((sum, l) => sum + (l.monthly ?? 0), 0),
      reason: gap ? cost.reason : null,
    };
  }
  const more = lines.reduce((sum, l) => sum + (l.monthly ?? 0), 0) - before;
  const c = estimate.coverage;
  return {
    ...evaluation,
    estimate: {
      ...estimate,
      total_monthly: estimate.total_monthly + more,
      range: { low: estimate.range.low + more, high: estimate.range.high + more },
      totals_by_provider: {
        ...estimate.totals_by_provider,
        aws: (estimate.totals_by_provider.aws ?? 0) + more,
      },
      coverage: {
        ...c,
        score: (c.priced + c.priced_with_assumptions + c.free) / Math.max(1, c.total - c.excluded),
      },
      unpriced_notes: estimate.unpriced_notes.filter((n) => {
        const mine = lines.filter((l) => l.address === n.address);
        return n.component_id === null
          ? !mine.some((l) => l.own_price)
          : mine.some((l) => l.component_id === n.component_id && l.monthly === null);
      }),
    },
  };
}
