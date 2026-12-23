import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { parseDocument } from "yaml";

import { rateBasis } from "@/components/definitions/DriverForm";
import { RelationForm } from "@/components/definitions/RelationForm";
import { plainRoute, plainTarget, readRelations, relationDetails } from "@/lib/definitions/yamlDoc";

const yaml = [
  "version: 1",
  "relations:",
  "  - op: api_request",
  "    to: {type: aws_cloudfront_distribution}",
  "    then:",
  "      to: {type: aws_lb}",
  "      then: {to: {type: aws_instance, tags: {role: api}}, split: even}",
  "  - op: object_get",
  "    actions: [page_view]",
  "    to: {type: aws_cloudfront_distribution}",
  "    miss_ratio: 0.03",
  "    miss_to: {type: aws_s3_bucket}",
  "  - op: db_write",
  "    to: {type: aws_db_instance, tags: {role: primary}}",
  "    replicate_to:",
  "      - {type: aws_db_instance, tags: {role: primary}, derived: standby}",
  "      - {type: aws_db_instance, tags: {role: replica}}",
  "",
].join("\n");

describe("definitions in plain words", () => {
  it("names selector targets by type and tags", () => {
    expect(plainTarget({ type: "aws_lb" })).toBe("every aws_lb");
    expect(plainTarget({ type: "aws_instance", tags: { role: "api" } })).toBe(
      "aws_instance with role=api",
    );
    expect(plainTarget({ type: "aws_db_instance", derived: "standby" })).toBe(
      "the standby of every aws_db_instance",
    );
    expect(plainTarget("aws_lb.web")).toBe("aws_lb.web");
  });

  it("reads nested routes, cache misses and copies", () => {
    const rel = readRelations(parseDocument(yaml));
    expect(rel[0]?.targetText).toBe("every aws_cloudfront_distribution");
    expect(relationDetails(rel[0]?.extra ?? {})).toEqual([
      "then every aws_lb, then aws_instance with role=api (split evenly)",
    ]);
    expect(relationDetails(rel[1]?.extra ?? {})).toEqual([
      "only for page_view",
      "3% miss and go to every aws_s3_bucket",
    ]);
    expect(relationDetails(rel[2]?.extra ?? {})).toEqual([
      "copied to the standby of aws_db_instance with role=primary and aws_db_instance with role=replica",
    ]);
    expect(plainRoute({ to: { type: "aws_lb" } })).toBe("every aws_lb");
  });

  it("shows selector targets and routes in the form, never raw JSON", () => {
    render(
      <RelationForm
        relations={readRelations(parseDocument(yaml))}
        targets={[]}
        scanLabel="Scan 7"
        onTarget={() => undefined}
      />,
    );
    expect(screen.getAllByText("every aws_cloudfront_distribution")).toHaveLength(2);
    expect(screen.getByText(/then aws_instance with role=api \(split evenly\)/)).toBeTruthy();
    expect(document.body.textContent).not.toContain('{"');
  });

  it("gives a rate with no base driver as a plain interval", () => {
    expect(rateBasis(null, "second")).toBe("every second");
    expect(rateBasis("daily_active_users", "day")).toBe("per daily_active_users, every day");
    expect(rateBasis(null, null)).toBe("every second");
  });
});
