import { describe, expect, it } from "vitest";
import { ImportReadError, readBenchmarkOutput } from "@/lib/mocks/benchmark-import";
import { overrides, splitMatch } from "@/lib/benchmarks/types";
import { capacityText, dateText, hostOf } from "@/lib/benchmarks/format";
import { libraryFixture, projectFixture } from "@/lib/mocks/benchmarks";
import { filterEntries } from "@/components/benchmarks/BenchmarksScreen";

function first<T>(list: readonly T[]): T {
  const item = list[0];
  if (item === undefined) throw new Error("empty list");
  return item;
}

const match = { provider: "aws", type: "aws_db_instance" };
const PGBENCH = `transaction type: <builtin: TPC-B (sort of)>
scaling factor: 50
number of clients: 16
tps = 1490.2 (including connections establishing)
tps = 1540.130021 (without initial connection time)
`;
const SYSBENCH = `Number of threads: 8
SQL statistics:
    queries performed:
        read:                            700000
        write:                           200000
General statistics:
    total time:                          60.0004s
`;

describe("reading benchmark output in mock mode", () => {
  it("pgbench TPC-B gives read and write entries from the tps without connection time", () => {
    const entries = readBenchmarkOutput({
      tool: "pgbench",
      output: PGBENCH,
      match,
      retrieved: "2026-12-19",
    });
    expect(entries.map((e) => e.dimension)).toEqual(["db_write_per_s", "db_read_per_s"]);
    expect(entries[0]?.capacity).toBeCloseTo(1540.13);
    expect(entries[0]?.method).toBe("user_measured");
    expect(entries[0]?.source).toEqual({
      title: "pgbench run on 2026-12-19",
      url: null,
      retrieved: "2026-12-19",
    });
    expect(entries[0]?.conditions).toContain("clients 16");
  });

  it("sysbench divides query counts by run time", () => {
    const entries = readBenchmarkOutput({
      tool: "sysbench",
      output: SYSBENCH,
      match,
      retrieved: "2026-12-19",
    });
    expect(entries.find((e) => e.dimension === "db_read_per_s")?.capacity).toBeCloseTo(
      700000 / 60.0004,
    );
    expect(entries.find((e) => e.dimension === "db_write_per_s")?.capacity).toBeCloseTo(
      200000 / 60.0004,
    );
  });

  it("k6 and JMeter give an api_request_per_s entry", () => {
    const k6 = readBenchmarkOutput({
      tool: "k6",
      output: JSON.stringify({ metrics: { http_reqs: { count: 72000, rate: 1200 } } }),
      match,
      retrieved: "2026-12-19",
    });
    expect(k6[0]).toMatchObject({ dimension: "api_request_per_s", capacity: 1200 });
    const jm = readBenchmarkOutput({
      tool: "jmeter",
      output: "Label,# Samples,Throughput\nGET /a,10,600/min\nTOTAL,10,1000.0/sec\n",
      match,
      retrieved: "2026-12-19",
    });
    expect(jm[0]?.capacity).toBe(1000);
  });

  it("refuses custom scripts, empty output and a missing type", () => {
    expect(() =>
      readBenchmarkOutput({
        tool: "pgbench",
        output: "transaction type: multiple scripts\ntps = 3",
        match,
        retrieved: "2026-12-19",
      }),
    ).toThrow(/custom script/);
    expect(() =>
      readBenchmarkOutput({ tool: "k6", output: "  ", match, retrieved: "2026-12-19" }),
    ).toThrow(ImportReadError);
    expect(() =>
      readBenchmarkOutput({
        tool: "k6",
        output: "{}",
        match: { provider: "aws", type: "" },
        retrieved: "2026-12-19",
      }),
    ).toThrow(/resource type/);
  });

  it("the same run imported twice gets the same id", () => {
    const a = readBenchmarkOutput({
      tool: "pgbench",
      output: PGBENCH,
      match,
      retrieved: "2026-12-19",
    });
    const b = readBenchmarkOutput({
      tool: "pgbench",
      output: PGBENCH,
      match,
      retrieved: "2026-12-19",
    });
    expect(a.map((e) => e.id)).toEqual(b.map((e) => e.id));
  });
});

describe("benchmark entries", () => {
  it("every library fixture entry has a source with a URL and a retrieval date", () => {
    expect(libraryFixture.length).toBeGreaterThan(0);
    for (const e of libraryFixture) {
      expect(e.source.url).toMatch(/^https:\/\//);
      expect(e.source.retrieved).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    }
  });

  it("a project entry replaces a library entry with the same match keys and dimension", () => {
    const lib = {
      ...first(libraryFixture),
      match: { provider: "aws", type: "aws_db_instance" },
      dimension: "db_write_per_s",
    };
    expect(overrides(first(projectFixture), lib)).toBe(true);
    expect(overrides(first(projectFixture), { ...lib, dimension: "connections" })).toBe(false);
    expect(
      overrides(first(projectFixture), { ...lib, match: { ...lib.match, engine: "mysql" } }),
    ).toBe(false);
  });

  it("filters by provider, dimension, method and text", () => {
    const none = { text: "", provider: "", dimension: "", method: "" };
    expect(filterEntries(libraryFixture, none)).toHaveLength(libraryFixture.length);
    expect(
      filterEntries(libraryFixture, { ...none, provider: "gcp" }).every(
        (e) => e.match.provider === "gcp",
      ),
    ).toBe(true);
    expect(
      filterEntries(libraryFixture, { ...none, method: "derived" }).every(
        (e) => e.method === "derived",
      ),
    ).toBe(true);
    expect(filterEntries(libraryFixture, { ...none, text: "dynamodb" }).length).toBeGreaterThan(0);
    expect(filterEntries(libraryFixture, { ...none, text: "no-such-thing" })).toHaveLength(0);
  });

  it("formats capacity, dates and hosts", () => {
    expect(capacityText({ capacity: 3000, unit: "ops/s" })).toBe("3,000 ops/s");
    expect(capacityText({ capacity: null, unit: "B/s" })).toBe("From formula");
    expect(dateText("2026-12-20")).toBe("20 Dec 2026");
    expect(hostOf("https://docs.aws.amazon.com/x")).toBe("docs.aws.amazon.com");
    expect(hostOf(null)).toBeNull();
    expect(splitMatch({ provider: "aws", type: "t", engine: "redis" }).rest).toEqual([
      ["engine", "redis"],
    ]);
  });
});
