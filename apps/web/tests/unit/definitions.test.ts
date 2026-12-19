import { describe, expect, it } from "vitest";
import {
  addDriver,
  lineOf,
  parse,
  readActions,
  readDrivers,
  readRelations,
  setDriverField,
} from "@/lib/definitions/yamlDoc";
import { mockDefinitionYaml } from "@/lib/mocks/definitions";

describe("definition document", () => {
  it("form edit keeps a comment in the script", () => {
    const doc = parse(mockDefinitionYaml);
    setDriverField(doc, "users", "value", 5000);
    const out = doc.toString();
    expect(out).toContain("# dating app, v3");
    expect(out).toContain("# sessions cache is planned; not in the stack yet");
    expect(out).toMatch(/users: \{ kind: count, value: 5000 \}/);
    expect(readDrivers(parse(out)).find((d) => d.name === "users")?.value).toBe(5000);
  });

  it("reads drivers, actions and relations", () => {
    const doc = parse(mockDefinitionYaml);
    expect(readDrivers(doc).map((d) => d.name)).toEqual([
      "users",
      "messages_per_user",
      "images_per_user",
      "peak_factor",
    ]);
    expect(readDrivers(doc)[1]).toMatchObject({ kind: "rate", per: "users", every: "second" });
    expect(readActions(doc).find((a) => a.name === "send_message")).toMatchObject({
      latency_ms: 120,
      ops: { db_write: 2 },
    });
    const rel = readRelations(doc);
    expect(rel).toHaveLength(7);
    expect(rel[6]).toMatchObject({ op: "cache_read", target: "aws_elasticache_cluster.sessions" });
    expect(rel[4]).toMatchObject({ op: "push_notification", via: "aws_nat_gateway.main" });
  });

  it("finds the line of a diagnostic path", () => {
    const doc = parse(mockDefinitionYaml);
    const line = lineOf(doc, mockDefinitionYaml, "relations[6].to");
    expect(mockDefinitionYaml.split("\n")[(line ?? 0) - 1]).toContain(
      "aws_elasticache_cluster.sessions",
    );
    expect(lineOf(doc, mockDefinitionYaml, "actions.send_message.rate")).toBe(10);
    expect(lineOf(doc, mockDefinitionYaml, "nothing.here")).toBeNull();
  });

  it("adds a driver as a flow map", () => {
    const doc = parse(mockDefinitionYaml);
    addDriver(doc, "matches_per_user");
    expect(doc.toString()).toContain("matches_per_user: { kind: count, value: 0 }");
  });
});
