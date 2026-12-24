import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { toEvaluation } from "@/lib/api/adapters";
import {
  actionDriversFromTrace,
  actionsFromTrace,
  driversFromTrace,
  hopsOf,
  toLoad,
  toSweep,
  traceTree,
  INTERNET,
} from "@/lib/api/load-adapter";
import type { Schema } from "@/lib/api/types";
import { evaluationOut } from "./server-fixtures";

/** The core engine's golden load result for the dating app fixture, as the server sends it. */
const GOLDEN = join(
  __dirname,
  "../../../../../packages/core/tests/fixtures/definitions/dating_app.expected.load.json",
);
const golden = JSON.parse(readFileSync(GOLDEN, "utf8")) as Schema<"LoadResult">;

const SWEEP: Schema<"Sweep"> = {
  points: [
    {
      scale: 0.5,
      total_usd: "80.00",
      util_peak: { "aws_db_instance.main|db_write_per_s": 0.4 },
      unpriced: 1,
    },
    {
      scale: 1,
      total_usd: null,
      util_peak: { "aws_db_instance.main|db_write_per_s": 0.8 },
      unpriced: 3,
    },
  ],
};

describe("load result from the server", () => {
  const load = toLoad(golden, 1);

  it("reads the peak factor the routing used", () => {
    expect(load.peak_factor).toBe(golden.routing.peak_factor);
  });

  it("groups utilisation by resource with the highest assessable peak", () => {
    const db = load.resources["aws_db_instance.main"];
    expect(db?.dimensions.length).toBeGreaterThan(0);
    const peaks = golden.utilisation
      .filter((u) => u.address === "aws_db_instance.main" && u.band !== "not_assessable")
      .map((u) => u.util_peak ?? 0);
    expect(db?.peak_utilisation).toBe(Math.max(...peaks));
    const write = db?.dimensions.find((d) => d.dimension === "db_write_per_s");
    expect(write?.benchmark).not.toBeNull();
    expect(write?.capacity).toBeGreaterThan(0);
    expect(write?.trace?.children.length).toBeGreaterThan(0);
  });

  it("leaves pairs without a capacity unassessed, with the server's reason", () => {
    const cdn = load.resources["aws_cloudfront_distribution.media"]?.dimensions.find(
      (d) => d.dimension === "network_bps",
    );
    expect(cdn).toMatchObject({ capacity: null, utilisation: null, benchmark: null });
    expect(cdn?.reason).toContain("no benchmark");
    expect(cdn?.demand_expected).toBe(256000000);
  });

  it("keeps the bottleneck order and saturation scales", () => {
    expect(load.bottlenecks[0]).toEqual({
      rank: 1,
      address: "aws_db_instance.main",
      dimension: "db_write_per_s",
      utilisation: golden.bottlenecks[0]?.util_peak,
      saturation_scale: 0.06,
      saturation_driver_value: null,
    });
    expect(load.bottlenecks).toHaveLength(golden.bottlenecks.length);
  });

  it("reads drivers and action rates from the trace", () => {
    expect(load.drivers.map((d) => d.name)).toEqual([
      "images_per_user",
      "messages_per_user",
      "peak_factor",
      "users",
    ]);
    expect(load.drivers.find((d) => d.name === "users")).toMatchObject({
      kind: "count",
      value: 1000,
      per_second: null,
    });
    // A rate driver is per entity of its `per` driver; per_second is the total across them.
    expect(load.drivers.find((d) => d.name === "images_per_user")).toMatchObject({
      kind: "rate",
      per: "users",
      value: 1,
      per_second: 1000,
    });
    expect(Object.keys(load.actions).sort()).toEqual([
      "send_message",
      "upload_image",
      "view_image",
    ]);
    expect(load.actions).toEqual(actionsFromTrace(golden.trace));
    expect(driversFromTrace({})).toEqual([]);
  });

  it("multiplies a per-entity rate by its count driver, scaled when the scenario scales", () => {
    // 1,000,000 users at 100 orders per user per day is about 1,157 orders per second.
    const trace = {
      a: { label: "driver users: 1e+06 (scenario value)", value: 1_000_000, unit: "users" },
      b: {
        label: "driver orders: 100 per users per day (scenario value)",
        value: 100 / 86_400,
        unit: "/s per users",
      },
      c: {
        label: "driver page_views: 100 per users per hour (scenario value)",
        value: 100 / 3_600,
        unit: "/s per users",
      },
    } as unknown as Parameters<typeof driversFromTrace>[0];
    const drivers = driversFromTrace(trace);
    expect(drivers.find((d) => d.name === "orders")?.per_second).toBeCloseTo(1157.41, 1);
    expect(drivers.find((d) => d.name === "page_views")?.per_second).toBeCloseTo(27_777.78, 1);
    const scaled = {
      ...trace,
      d: { label: "driver users at scale 2", value: 2_000_000, unit: "users" },
    } as unknown as Parameters<typeof driversFromTrace>[0];
    expect(driversFromTrace(scaled).find((d) => d.name === "orders")?.per_second).toBeCloseTo(
      2314.81,
      1,
    );
  });

  it("names the drivers each action's rate reads", () => {
    expect(load.action_drivers).toEqual({
      send_message: ["messages_per_user", "users"],
      upload_image: ["images_per_user", "users"],
      view_image: ["images_per_user", "users"],
    });
    expect(actionDriversFromTrace({})).toEqual({});
  });

  it("keeps the routing's hops, entries from the internet included", () => {
    expect(load.hops).toEqual(hopsOf(golden));
    expect(load.hops).toHaveLength(golden.routing.hops.length);
    expect(load.hops).toContainEqual({
      source: "internet",
      target: "aws_lb.api",
      operation: "api_request",
      unit: "ops/s",
      per_second: 1500,
      by_action: { send_message: 1000, upload_image: 500 },
    });
  });

  it("turns data flow edges into edge loads with the target's operation rate", () => {
    // The bucket serves 25 object gets per second, the cache misses of 500 views.
    const id = "aws_cloudfront_distribution.media->aws_s3_bucket.media:data_flow#1";
    expect(load.edges[id]).toMatchObject({
      edge_id: id,
      operation: "object_get",
      ops_per_second: 25,
      by_action: { view_image: 25 },
      monthly_cost: null,
    });
    // Plus one edge from the clients to each place their traffic comes in.
    const entries = Object.values(load.edges).filter((e) => e.from === INTERNET);
    expect(entries.map((e) => e.to).sort()).toEqual([
      "aws_cloudfront_distribution.media",
      "aws_lb.api",
    ]);
    expect(Object.keys(load.edges)).toHaveLength(golden.routing.edges.length + entries.length);
  });

  it("flattens the division matrix into links without a driver", () => {
    expect(load.division.actions).toEqual(golden.division.actions);
    expect(load.division.drivers).toEqual([]);
    expect(load.division.links.length).toBeGreaterThan(0);
    expect(load.division.links.every((l) => l.driver === null && l.ops_per_second > 0)).toBe(true);
  });

  it("has no time profile when the inputs had none", () => {
    expect(load.time_profile).toBeNull();
    const withProfile = toLoad(
      {
        ...golden,
        time_of_day: [{ hour: 0, scale: 0.5, util_peak_max: 0.2, top_address: "a" }],
      },
      1,
    );
    expect(withProfile.time_profile).toEqual([{ hour: 0, factor: 0.5 }]);
  });
});

describe("trace", () => {
  it("nests children and names benchmark sources", () => {
    const tree = traceTree(
      {
        n1: { id: "n1", label: "capacity", value: 10, unit: "ops/s", ref: "b1" },
        n2: { id: "n2", label: "demand", value: 5, unit: "ops/s", children: [] },
        n3: { id: "n3", label: "util", value: 0.5, unit: "", children: ["n1", "n2", "missing"] },
      },
      "n3",
      new Map([["b1", { id: "b1", label: "Vendor docs", url: "https://example.com/b1" }]]),
    );
    expect(tree?.children.map((c) => c.label)).toEqual(["capacity", "demand"]);
    expect(tree?.children[0]?.source).toEqual({
      label: "Vendor docs",
      url: "https://example.com/b1",
    });
    expect(traceTree({}, "n1")).toBeNull();
  });
});

describe("sweep", () => {
  it("turns points into one series per resource and dimension", () => {
    expect(toSweep(SWEEP)).toEqual({
      driver: "driver scale",
      base_value: 1,
      scales: [0.5, 1],
      series: [
        { address: "aws_db_instance.main", dimension: "db_write_per_s", utilisation: [0.4, 0.8] },
      ],
      monthly_cost: [80, null],
      unpriced: [1, 3],
    });
    expect(toSweep(null)).toBeNull();
    expect(toSweep({ points: [] })).toBeNull();
  });

  it("is attached to the evaluation's load view", () => {
    const out = { ...evaluationOut("100", "70"), load: golden, sweep: SWEEP };
    const evaluation = toEvaluation(out, "scn-base", 1, "now");
    expect(evaluation.load.sweep?.scales).toEqual([0.5, 1]);
    expect(evaluation.load.bottlenecks[0]?.address).toBe("aws_db_instance.main");
  });
});
