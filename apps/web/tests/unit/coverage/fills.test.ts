import { describe, expect, it } from "vitest";
import { parseFill } from "@/components/coverage/FillField";
import { buildFills, fillCount } from "@/components/coverage/fills";
import type { UnknownItem } from "@/lib/api/types";

const base: UnknownItem = {
  id: "u1",
  group: "variable_without_value",
  address: "aws_instance.api[*]",
  attribute: "count",
  variable: null,
  depends_on_vars: [],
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
});
