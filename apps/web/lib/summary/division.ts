import type { Evaluation, GraphResource, GraphView, JSONValue } from "../api/types";
import { trafficByResource } from "../diagram/loadflow";
import { count, money, percent } from "../format";
import { humanise, kindOf } from "./names";
import type { Point, Summary } from "./text";

const TOP = 5;

interface Share {
  label: string;
  /** The singular, for a kind of service with one member. */
  one: string;
  members: number;
  monthly: number;
  traffic: number;
}

const str = (v: JSONValue): string | null => (typeof v === "string" && v ? v : null);

/**
 * The Division view in words: how cost and traffic split by region, network, subnet, kind of
 * service, and by the driver that causes them.
 */
export function divisionSummary(view: GraphView, evaluation: Evaluation): Summary {
  const costs = evaluation.estimate.resources;
  const traffic = trafficByResource(evaluation.load);
  // Free allowances are taken off the whole bill, not off one resource, so shares are of what
  // the resources cost before them.
  const total = view.resources.reduce((s, r) => s + (costs[r.address]?.monthly ?? 0), 0);
  const allTraffic = [...traffic.values()].reduce((s, n) => s + n, 0);
  const label = (v: string) => view.labels[v] ?? v;

  const split = (
    keyOf: (r: GraphResource) => string | null,
    oneOf: (r: GraphResource) => string = keyOf as (r: GraphResource) => string,
  ): Share[] => {
    const out = new Map<string, Share>();
    for (const r of view.resources) {
      const key = keyOf(r);
      if (key === null) continue;
      const s = out.get(key) ?? { label: key, one: oneOf(r), members: 0, monthly: 0, traffic: 0 };
      const monthly = costs[r.address]?.monthly ?? 0;
      const load = traffic.get(r.address) ?? 0;
      // Parts that only configure another one, such as a listener, aren't one more of its kind.
      if (monthly > 0 || load > 0) s.members += 1;
      s.monthly += monthly;
      s.traffic += load;
      out.set(key, s);
    }
    return [...out.values()]
      .filter((s) => s.monthly > 0 || s.traffic > 0)
      .sort((a, b) => b.monthly - a.monthly || b.traffic - a.traffic);
  };

  const line = (s: Share, what?: string): Point => ({
    text: [
      `${s.label}${what ? ` (${what})` : ""}: `,
      s.monthly > 0
        ? `${money(s.monthly)} a month${total > 0 ? ` (${percent(s.monthly / total)})` : ""}`
        : "no cost",
      allTraffic > 0
        ? s.traffic > 0
          ? `, ${percent(s.traffic / allTraffic)} of the traffic`
          : ", no traffic"
        : "",
      ".",
    ],
  });

  const sections: Summary["sections"] = [];
  const regions = split((r) => {
    const v = str(r.placement.region.value);
    return v ? label(v) : "No single region (global)";
  });
  if (regions.length) sections.push({ title: "By region", points: regions.map((s) => line(s)) });

  const networks = split((r) => {
    const v = str(r.placement.network_id.value);
    return v ? label(v) : "Outside any network";
  });
  if (networks.length > 1 || networks.some((n) => n.label !== "Outside any network"))
    sections.push({ title: "By network", points: networks.map((s) => line(s)) });

  const subnets = split((r) => {
    const v = str(r.placement.subnet_id.value);
    if (!v) return null;
    const zone = str(r.placement.zone.value);
    return zone ? `${label(v)}, ${label(zone)}` : label(v);
  });
  if (subnets.length)
    sections.push({ title: "By subnet", points: subnets.slice(0, TOP).map((s) => line(s)) });

  const kinds = split(
    (r) => kindOf(r.type, true),
    (r) => kindOf(r.type),
  );
  if (kinds.length)
    sections.push({
      title: "By kind of service",
      points: kinds
        .slice(0, TOP + 1)
        .map((s) =>
          line({ ...s, label: `${String(s.members)} ${s.members === 1 ? s.one : s.label}` }),
        ),
    });

  // What each driver causes.
  const byDriver = new Map<string, { ops: number; monthly: number }>();
  for (const l of evaluation.load.division.links) {
    const key = l.driver ?? l.action;
    const d = byDriver.get(key) ?? { ops: 0, monthly: 0 };
    d.ops += l.ops_per_second;
    d.monthly += l.monthly_cost;
    byDriver.set(key, d);
  }
  const allOps = [...byDriver.values()].reduce((s, d) => s + d.ops, 0);
  if (byDriver.size) {
    sections.push({
      title: "By driver",
      points: [...byDriver.entries()]
        .sort((a, b) => b[1].ops - a[1].ops)
        .map(([d, v]) => ({
          text: [
            `${humanise(d)}: ${allOps > 0 ? percent(v.ops / allOps) : "none"} of the operations`,
            v.monthly > 0 ? ` and about ${money(v.monthly)} a month of the cost it drives` : "",
            ".",
          ],
        })),
    });
  }

  const top = regions[0];
  const lead =
    top && total > 0
      ? [
          `Most of the cost sits in ${top.label} (${percent(top.monthly / total)}).`,
          kinds[0]
            ? kinds[0].members === 1
              ? ` By kind of service, the ${kinds[0].one} costs the most, ${money(kinds[0].monthly)} a month.`
              : ` By kind of service, the ${kinds[0].label} cost the most, ${money(kinds[0].monthly)} a month.`
            : "",
        ]
      : ["How cost and traffic split by place, kind of service and driver."];

  return {
    title: "Division",
    lead,
    sections,
    details: [
      {
        caption: "Cost and traffic by resource",
        headers: ["Resource", "Kind", "Monthly", "Traffic"],
        rows: view.resources
          .filter((r) => (costs[r.address]?.monthly ?? 0) > 0 || traffic.has(r.address))
          .map((r) => [
            r.address,
            kindOf(r.type),
            money(costs[r.address]?.monthly ?? 0),
            traffic.has(r.address) ? `${count(traffic.get(r.address))}/s` : "none",
          ]),
      },
    ],
  };
}
