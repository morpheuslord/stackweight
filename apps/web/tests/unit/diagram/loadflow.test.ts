import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { toLoad } from "@/lib/api/load-adapter";
import type { GraphView, LoadHop, LoadResult, Schema } from "@/lib/api/types";
import {
  buildLoadFlow,
  entryDriverOf,
  COLUMN_GAP,
  labelPoint,
  labelledLinks,
  LINK_MAX,
  LINK_MIN,
  linkEnds,
  linkLabel,
  linkPath,
  linkWidth,
  MAX_LINK_LABELS,
  shareLabel,
  traceOf,
  trafficByResource,
} from "@/lib/diagram/loadflow";
import { emptyLoad } from "@/lib/api/load-adapter";
import { evaluation, graph } from "../../fixtures";

const GOLDEN = join(
  __dirname,
  "../../../../../packages/core/tests/fixtures/definitions/dating_app.expected.load.json",
);
const serverLoad = toLoad(JSON.parse(readFileSync(GOLDEN, "utf8")) as Schema<"LoadResult">, 1);
const bareView: GraphView = {
  scan_id: "s",
  resources: [],
  edges: [],
  security_groups: [],
  externals: [],
  labels: {},
  access: null,
};

function hop(source: string, target: string, per: number, action = "act"): LoadHop {
  return {
    source,
    target,
    operation: "api_request",
    unit: "ops/s",
    per_second: per,
    by_action: { [action]: per },
  };
}

function loadWith(hops: LoadHop[], patch: Partial<LoadResult> = {}): LoadResult {
  return {
    ...emptyLoad(1),
    drivers: [
      {
        name: "users",
        kind: "count",
        value: 100,
        unit: "users",
        per: null,
        every: null,
        per_second: null,
      },
    ],
    actions: { act: 100 },
    action_drivers: { act: ["users"] },
    hops,
    ...patch,
  };
}

describe("load flow from the engine's hops", () => {
  const model = buildLoadFlow(bareView, serverLoad);
  const byId = new Map(model.nodes.map((n) => [n.id, n]));
  const link = (id: string) => model.links.find((l) => l.id === id);

  it("enters at one node per driver, in the first column", () => {
    const entries = model.nodes.filter((n) => n.kind === "driver");
    expect(entries.map((n) => n.label).sort()).toEqual(["images_per_user", "messages_per_user"]);
    expect(entries.every((n) => n.column === 0)).toBe(true);
    expect(model.drivers).toEqual(entries.map((n) => n.label));
    const images = byId.get("driver:images_per_user")?.driver;
    expect(images).toMatchObject({ kind: "rate", per: "users", per_count: 1000 });
    expect(images?.per_second).toBeCloseTo(1000);
    expect(images?.actions.map((a) => a.name).sort()).toEqual(["upload_image", "view_image"]);
  });

  it("splits traffic from outside by the driver behind each action", () => {
    expect(link("driver:messages_per_user->aws_lb.api")?.per_second).toBeCloseTo(1000);
    expect(link("driver:images_per_user->aws_lb.api")?.per_second).toBeCloseTo(500);
    expect(link("driver:images_per_user->aws_cloudfront_distribution.media")?.per_second).toBe(500);
  });

  it("follows the definition left to right and ends at storage or outside", () => {
    const col = (id: string) => byId.get(id)?.column ?? -1;
    expect(col("aws_lb.api")).toBe(1);
    expect(col("aws_instance.api[0]")).toBe(2);
    expect(col("aws_db_instance.main")).toBe(3);
    const last = Math.max(...model.nodes.map((n) => n.column));
    for (const id of ["aws_db_instance.main#standby", "aws_s3_bucket.media", "out:internet"]) {
      expect(byId.get(id)).toMatchObject({ column: last, output: true });
    }
    expect(link("aws_nat_gateway.a->out:internet")?.per_second).toBeCloseTo(1000);
    expect(byId.get("out:internet")?.label).toBe("Internet");
    expect(model.columns.map((c) => c.title)).toEqual([
      "Where traffic enters",
      "Processing",
      "Processing",
      "Processing",
      "Where it ends",
    ]);
  });

  it("draws counted operations, not compute time or bytes already on a request path", () => {
    expect(
      model.links.some((l) => l.source.startsWith("driver:") && l.target.includes("api[")),
    ).toBe(false);
    expect(model.links.every((l) => l.kind === "requests")).toBe(true);
    expect(link("aws_instance.api[0]->aws_db_instance.main")?.operations).toEqual(["db_write"]);
  });

  it("gives every resource its share of the traffic, adding up to the whole", () => {
    const resources = model.nodes.filter((n) => n.kind === "resource");
    expect(resources.reduce((s, n) => s + n.share, 0)).toBeCloseTo(1);
    const lb = byId.get("aws_lb.api");
    expect(lb?.inbound).toBeCloseTo(1500);
    expect(lb?.share).toBeCloseTo(1500 / model.totalHandled);
    expect(byId.get("out:internet")?.share).toBe(0);
  });

  it("ranks the top bottlenecks once each", () => {
    const ranked = model.nodes.filter((n) => n.rank !== null).map((n) => [n.rank, n.id]);
    expect(ranked.length).toBeLessThanOrEqual(3);
    expect(new Set(ranked.map(([r]) => r)).size).toBe(ranked.length);
    expect(byId.get(serverLoad.bottlenecks[0]?.address ?? "")?.rank).toBe(1);
  });

  it("stacks links on each side without overlap and lays columns apart", () => {
    const outOfLb = model.links
      .filter((l) => l.source === "aws_lb.api")
      .sort((a, b) => a.sourceOffset - b.sourceOffset);
    for (let i = 1; i < outOfLb.length; i += 1) {
      const a = outOfLb[i - 1];
      const b = outOfLb[i];
      if (!a || !b) continue;
      expect(b.sourceOffset - a.sourceOffset).toBeGreaterThanOrEqual(
        (a.width + b.width) / 2 - 0.001,
      );
    }
    const xs = model.columns.map((c) => c.x);
    expect(xs).toEqual([...xs].sort((a, b) => a - b));
    expect(model.width).toBeGreaterThan(xs.at(-1) ?? 0);
  });
});

describe("load flow in mock mode", () => {
  const model = buildLoadFlow(graph, evaluation.load);

  it("uses the stack's labels and names third-party services", () => {
    const fcm = model.nodes.find((n) => n.id === "out:ext:fcm");
    expect(fcm?.kind).toBe("outside");
    expect(fcm?.label).not.toBe("ext:fcm");
    expect(model.nodes.find((n) => n.id === "aws_lb.public")?.type).toBe("aws_lb");
  });

  it("draws log bytes as a data line where no request joins the same ends", () => {
    const logs = model.links.filter((l) => l.target === "aws_cloudwatch_log_group.app");
    expect(logs.length).toBeGreaterThan(0);
    expect(logs.every((l) => l.kind === "data")).toBe(true);
    expect(linkLabel(logs[0] ?? { kind: "data", per_second: 0 })).toMatch(/B\/s$/);
  });

  it("groups resources no traffic reaches, managed ones first", () => {
    const onPath = new Set(model.nodes.map((n) => n.id));
    expect(model.offPath.length).toBeGreaterThan(0);
    expect(model.offPath.some((a) => onPath.has(a))).toBe(false);
    const free = model.offPath.map((a) => graph.resources.find((r) => r.address === a)?.free);
    expect(free).toEqual([...free].sort((a, b) => Number(a) - Number(b)));
  });

  it("traces one driver's path only", () => {
    const t = traceOf(model, "messages_per_user");
    expect(t?.nodes.has("aws_nat_gateway.main")).toBe(true);
    expect(t?.nodes.has("aws_cloudfront_distribution.media")).toBe(false);
    expect([...(t?.links ?? [])].every((id) => !id.includes("cloudfront"))).toBe(true);
    expect(traceOf(model, null)).toBeNull();
    const labelled = labelledLinks(model, "messages_per_user");
    expect([...labelled].every((id) => t?.links.has(id))).toBe(true);
    expect([...labelled].some((id) => id.endsWith(":data"))).toBe(false);
    expect(labelled.size).toBeGreaterThan(0);
    expect(labelledLinks(model, null).size).toBeLessThanOrEqual(MAX_LINK_LABELS);
  });

  it("is empty without hops", () => {
    const empty = buildLoadFlow(graph, emptyLoad(1));
    expect(empty.nodes).toEqual([]);
    expect(empty.links).toEqual([]);
    expect(empty.offPath).toHaveLength(graph.resources.length);
  });
});

describe("load flow parts", () => {
  it("prefers a rate driver, then a count, then the action itself", () => {
    const pick = entryDriverOf(
      loadWith([], {
        drivers: [
          ...loadWith([]).drivers,
          {
            name: "orders",
            kind: "rate",
            value: 1,
            unit: "/s",
            per: "users",
            every: "second",
            per_second: 100,
          },
        ],
        action_drivers: {
          buy: ["orders", "peak_factor", "users"],
          browse: ["users"],
          ghost: [],
        },
      }),
    );
    expect(pick("buy")).toBe("orders");
    expect(pick("browse")).toBe("users");
    expect(pick("ghost")).toBe("ghost");
  });

  it("widens links on a log scale with a floor", () => {
    expect(linkWidth(10, 1000, 10)).toBeCloseTo(
      LINK_MIN + (LINK_MAX - LINK_MIN) * (Math.log(2) / Math.log(101)),
    );
    expect(linkWidth(1000, 1000, 10)).toBe(LINK_MAX);
    expect(linkWidth(0, 1000, 10)).toBe(LINK_MIN);
    expect(linkWidth(100, 1000, 10)).toBeGreaterThan(linkWidth(50, 1000, 10));
    expect(linkWidth(5, 5)).toBe(LINK_MAX);
  });

  it("survives a cycle in the hops", () => {
    const m = buildLoadFlow(
      bareView,
      loadWith([hop("internet", "a", 100), hop("a", "b", 100), hop("b", "a", 10)]),
    );
    const cols = Object.fromEntries(m.nodes.map((n) => [n.id, n.column]));
    expect(cols).toMatchObject({ "driver:users": 0, a: 1, b: 2 });
  });

  it("prints a share with its rate", () => {
    expect(shareLabel(53, 0.12)).toBe("12% of traffic · 53/s");
    expect(shareLabel(1, 0.001)).toBe("<1% of traffic · 1/s");
  });

  it("curves each link from its source's right side to its target's left side", () => {
    const m = buildLoadFlow(bareView, loadWith([hop("internet", "a", 100)]));
    const nodes = new Map(m.nodes.map((n) => [n.id, n]));
    const l = m.links[0];
    const ends = l ? linkEnds(l, nodes) : null;
    const a = nodes.get("a");
    expect(ends?.to.x).toBe(a?.x);
    expect(ends?.from.x).toBe(
      (nodes.get("driver:users")?.x ?? 0) + (nodes.get("driver:users")?.width ?? 0),
    );
    expect(linkPath({ x: 0, y: 0 }, { x: 100, y: 50 })).toBe("M0,0 C50,0 50,50 100,50");
  });

  it("labels a long link in its first gap, a short one mid-curve", () => {
    expect(labelPoint({ x: 0, y: 0 }, { x: 100, y: 40 })).toEqual({ x: 50, y: 20 });
    const far = labelPoint({ x: 0, y: 0 }, { x: COLUMN_GAP * 6, y: 300 });
    expect(far.x).toBeCloseTo(COLUMN_GAP / 2, 0);
    expect(far.y).toBeLessThan(150);
  });

  it("measures traffic from hops, or from per-second demand without them", () => {
    expect(trafficByResource(loadWith([hop("internet", "a", 30), hop("a", "b", 20)]))).toEqual(
      new Map([
        ["a", 30],
        ["b", 20],
      ]),
    );
    const traffic = trafficByResource({ ...serverLoad, hops: [] });
    expect(traffic.get("aws_db_instance.main")).toBeCloseTo(2500);
    expect(trafficByResource({ ...evaluation.load, hops: [] }).get("aws_lb.public")).toBe(1500);
  });
});

describe("shares of a balancer's rules", () => {
  const send = evaluation.load.requests.find((r) => r.action === "send_message");
  const way = send?.routes?.[0];
  if (!send || !way) throw new Error("no send_message request with a route");
  const [one, two] = ["aws_instance.api[0]", "aws_instance.api[1]"];
  const divided = [
    { ...way, at: [one], share: 0.9 },
    { ...way, at: [two], share: 0.1 },
  ];
  const drawn = (load: Partial<LoadResult>) =>
    new Map(
      buildLoadFlow(graph, { ...evaluation.load, ...load }).links.map((l) => [
        `${l.source} ${l.target}`,
        l,
      ]),
    );

  it("prints the share a rule gives a group, and names the rule", () => {
    const links = drawn({ requests: [{ ...send, routes: divided }] });
    const link = links.get(`aws_lb.public ${one}`);
    expect(link?.divided).toBe(0.9);
    expect(link?.rules).toEqual(["aws_lb_listener.https, default action: 90%"]);
    expect(links.get(`aws_lb.public ${two}`)?.divided).toBe(0.1);
  });

  it("prints none where actions are divided in other ways", () => {
    const other = [
      { ...way, at: [one], share: 0.5 },
      { ...way, at: [two], share: 0.5 },
    ];
    const requests = [
      { ...send, routes: divided },
      { ...send, action: "upload_image", routes: other },
    ];
    const link = drawn({ requests }).get(`aws_lb.public ${one}`);
    expect(link?.divided).toBeNull();
    expect(link?.rules).toHaveLength(2);
  });

  it("takes the shares of a relation's hop", () => {
    const hop_shares = [{ relation: 0, hop: 1, source: "the listener", shares: { [one]: 0.75 } }];
    const link = drawn({ requests: [], hop_shares }).get(`aws_lb.public ${one}`);
    expect([link?.divided, link?.rules]).toEqual([0.75, ["the listener: 75%"]]);
  });
});
