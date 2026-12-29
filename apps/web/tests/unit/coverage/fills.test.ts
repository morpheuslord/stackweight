import { describe, expect, it } from "vitest";
import { parseFill } from "@/components/coverage/FillField";
import { buildFills, fillCount, figureField } from "@/components/coverage/fills";
import type { UnknownItem } from "@/lib/api/types";
import type { FigureRow } from "@/lib/review";

const base: UnknownItem = {
  id: "u1",
  group: "attribute",
  address: "aws_instance.api[*]",
  attribute: "count",
  variable: null,
  readers: ["aws_instance.api[*]"],
  read_by: "price",
  title: "Instance count",
  detail: "",
  fill: { label: "Instances", unit: null, kind: "count" },
  rescan_hint: null,
};

describe("parseFill", () => {
  it("accepts whole counts only", () => {
    expect(parseFill("count", "3")).toBe(3);
    expect(parseFill("count", "2.5")).toBeUndefined();
    expect(parseFill("count", "-1")).toBeUndefined();
  });
  it("parses numbers and keeps text", () => {
    expect(parseFill("number", "0.25")).toBe(0.25);
    expect(parseFill("number", "abc")).toBeUndefined();
    expect(parseFill("text", " eu-west-1 ")).toBe("eu-west-1");
    expect(parseFill("text", "  ")).toBeUndefined();
  });
});

describe("buildFills", () => {
  it("fills a placeholder count as an attribute", () => {
    const f = buildFills([base], { u1: "3" });
    expect(f).toEqual({ attributes: { "aws_instance.api[*]": { count: 3 } } });
    expect(fillCount(f)).toBe(1);
  });
  it("fills a bare variable once for every attribute that reads it", () => {
    const item = { ...base, id: "u2", variable: "api_count" };
    const f = buildFills([item], { u2: "4" });
    expect(f).toEqual({ variables: { api_count: 4 } });
  });
  it("skips empty and invalid values", () => {
    expect(buildFills([base], { u1: "x" })).toEqual({});
    expect(fillCount({})).toBe(0);
  });

  it("gives a usage figure to every resource, unless one has its own", () => {
    const use = (address: string) => ({ address, value: 1, low: 1, high: 1, monthly: 1 });
    const row: FigureRow = {
      key: "stored_bytes",
      uses: [use("aws_s3_bucket.a"), use("aws_s3_bucket.b")],
      monthly: 2,
      low: 2,
      high: 2,
      reason: null,
      reference: null,
    };
    const typed = {
      [figureField("stored_bytes")]: "20",
      [figureField("stored_bytes", "aws_s3_bucket.b")]: "0.5",
    };
    const f = buildFills([], typed, [row]);
    expect(f).toEqual({
      usage: {
        "aws_s3_bucket.a": { stored_bytes: 20e9 },
        "aws_s3_bucket.b": { stored_bytes: 5e8 },
      },
    });
    expect(fillCount(f)).toBe(1);
    expect(buildFills([], { [figureField("stored_bytes")]: "-3" }, [row])).toEqual({});
  });
});
