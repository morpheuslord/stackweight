import { describe, expect, it } from "vitest";
import { toFlow } from "@/lib/diagram/toFlow";
import { graph } from "../../fixtures";

const G_AWS = "g:aws";
const G_REGION = "g:aws/ap-south-1";
const G_VPC = "g:aws/ap-south-1/vpc-0a1f";
const G_AZ_A = `${G_VPC}/ap-south-1a`;
const G_PRV_A = `${G_AZ_A}/subnet-prv-a`;

describe("toFlow", () => {
  const { nodes, edges } = toFlow(graph, new Set());
  const byId = new Map(nodes.map((n) => [n.id, n]));

  it("groups nest provider > region > network > zone > subnet", () => {
    expect(byId.get(G_AWS)?.parentId).toBeUndefined();
    expect(byId.get(G_REGION)?.parentId).toBe(G_AWS);
    expect(byId.get(G_VPC)?.parentId).toBe(G_REGION);
    expect(byId.get(G_AZ_A)?.parentId).toBe(G_VPC);
    expect(byId.get(G_PRV_A)?.parentId).toBe(G_AZ_A);
    expect(byId.get("aws_db_instance.main")?.parentId).toBe(G_PRV_A);
    expect(byId.get(G_PRV_A)?.data).toMatchObject({ kind: "subnet", label: "private a" });
  });

  it("lists parents before their children", () => {
    const index = new Map(nodes.map((n, i) => [n.id, i]));
    for (const n of nodes) {
      if (n.parentId) expect(index.get(n.parentId) ?? Infinity).toBeLessThan(index.get(n.id) ?? -1);
    }
  });

  it("multi-zone resource sits in network group", () => {
    expect(byId.get("aws_lb.public")?.parentId).toBe(G_VPC);
  });

  it("puts regional and global resources in the region and provider groups", () => {
    expect(byId.get("aws_s3_bucket.media")?.parentId).toBe(G_REGION);
    expect(byId.get("aws_cloudfront_distribution.media")?.parentId).toBe(G_AWS);
    expect(byId.get("ext:users")?.parentId).toBeUndefined();
  });

  it("free types collapsed into chip by default", () => {
    expect(byId.has("aws_vpc.main")).toBe(false);
    const chip = byId.get(`free:${G_VPC}`);
    expect(chip?.type).toBe("chip");
    expect(chip?.data).toMatchObject({ kind: "free", count: 10 });
    expect(chip?.parentId).toBe(G_VPC);
  });

  it("shows free resources when their chip is expanded", () => {
    const expanded = toFlow(graph, new Set(), { expandedFree: new Set([`free:${G_VPC}`]) });
    expect(expanded.nodes.some((n) => n.id === "aws_vpc.main")).toBe(true);
  });

  it("marks derived nodes", () => {
    expect(byId.get("aws_db_instance.main#standby")?.type).toBe("derived");
  });

  it("keeps every edge between visible nodes", () => {
    expect(edges.some((e) => e.id === "aws_instance.api[0]->aws_db_instance.main")).toBe(true);
    expect(
      edges.find((e) => e.id === "aws_instance.api[2]->aws_db_instance.main")?.data?.crossesZone,
    ).toBe(true);
  });

  it("collapses a zone into a chip with member count and reroutes its edges", () => {
    const { nodes: n2, edges: e2 } = toFlow(graph, new Set([G_AZ_A]), {
      costs: { "aws_db_instance.main": 127 },
    });
    const chip = n2.find((n) => n.id === `collapsed:${G_AZ_A}`);
    expect(chip?.parentId).toBe(G_VPC);
    expect(chip?.data).toMatchObject({ kind: "collapsed", label: "az a" });
    expect((chip?.data as { count: number }).count).toBeGreaterThanOrEqual(5);
    expect((chip?.data as { monthly: number }).monthly).toBe(127);
    expect(n2.some((n) => n.id === "aws_db_instance.main" || n.id === G_PRV_A)).toBe(false);
    expect(e2.some((e) => e.source === "aws_lb.public" && e.target === `collapsed:${G_AZ_A}`)).toBe(
      true,
    );
    expect(e2.every((e) => e.source !== e.target)).toBe(true);
    expect(new Set(e2.map((e) => e.id)).size).toBe(e2.length);
  });
});
