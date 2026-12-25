import { readFileSync } from "node:fs";
import { join } from "node:path";
import { lineDiff } from "@/lib/history/diff";
import { describe, expect, it } from "vitest";
import {
  addDriver,
  lineOf,
  parse,
  readActions,
  readDrivers,
  readRelations,
  setDriverField,
  targetLabel,
  textLike,
} from "@/lib/definitions/yamlDoc";
import { relationsFor } from "@/lib/definitions/preview";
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

describe("relations with actions and selectors", () => {
  const yaml = [
    "version: 1",
    "actions:",
    "  view: {rate: '1', ops: {object_get: 1}}",
    "  sync: {rate: '1', ops: {object_get: 1}}",
    "relations:",
    "  - op: object_get",
    "    to: {type: aws_cloudfront_distribution}",
    "  - op: object_get",
    "    actions: [sync]",
    "    to: {type: aws_s3_bucket, tags: {role: media, env: prod}}",
    "    via: {type: aws_nat_gateway}",
    "  - op: object_get",
    "    to: {type: aws_db_instance, derived: standby}",
    "",
  ].join("\n");

  it("writes selectors as the server does", () => {
    const rel = readRelations(parse(yaml));
    expect(rel[0]).toMatchObject({
      target: null,
      targetLabel: "{type=aws_cloudfront_distribution}",
    });
    expect(rel[1]).toMatchObject({
      targetLabel: "{type=aws_s3_bucket, tags=env=prod,role=media}",
      viaLabel: "{type=aws_nat_gateway}",
    });
    expect(rel[2]?.targetLabel).toBe("{type=aws_db_instance, derived=standby}");
    expect(targetLabel(["a.b", { type: "t" }])).toBe("a.b, {type=t}");
  });

  it("gives each action the relations that name it, else the general ones", () => {
    const rel = readRelations(parse(yaml));
    expect(relationsFor("sync", "object_get", rel).map((r) => r.index)).toEqual([1]);
    expect(relationsFor("view", "object_get", rel).map((r) => r.index)).toEqual([0, 2]);
    expect(relationsFor("view", "db_read", rel)).toEqual([]);
  });

  it("changes only the line somebody edits, whatever spaces the file uses", () => {
    const source = readFileSync(
      join(
        import.meta.dirname,
        "../../../../packages/core/tests/fixtures/systems/photo_shop/load.yaml",
      ),
      "utf8",
    );
    const doc = parse(source);
    setDriverField(doc, "users", "value", 300000);
    const text = textLike(doc, source);
    expect(lineDiff(source, text)).toEqual([
      { op: "-", text: "  users: {kind: count, value: 200000, unit: users}" },
      { op: "+", text: "  users: {kind: count, value: 300000, unit: users}" },
    ]);
    expect(parse(text).toJS()).toEqual(doc.toJS());
  });
});
