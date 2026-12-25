import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { LineItems } from "@/components/inspector/LineItems";
import type { LineItem } from "@/lib/api/types";
import { costTotal } from "@/lib/format";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

describe("costTotal", () => {
  it("never shows $0 when nothing is priced", () => {
    expect(costTotal(0, 7)).toEqual({ text: "Unknown", note: "7 items not priced" });
    expect(costTotal(null, 1)).toEqual({ text: "Unknown", note: "1 item not priced" });
  });

  it("marks a total as partial when some items are unpriced", () => {
    expect(costTotal(897, 3)).toEqual({ text: "$897", note: "Partial: 3 items not priced" });
  });

  it("shows a plain total when every item is priced", () => {
    expect(costTotal(897, 0)).toEqual({ text: "$897", note: null });
    expect(costTotal(0, 0)).toEqual({ text: "$0", note: null });
  });
});

describe("LineItems total", () => {
  const line = (monthly: number | null, id: string): LineItem =>
    ({
      address: "aws_s3_bucket.uploads",
      component_id: id,
      description: id,
      quantity: null,
      unit: "",
      unit_price: null,
      monthly,
      category: "usage",
      sku: null,
      snapshot_id: null,
      sources: {},
      rule_id: null,
    }) as unknown as LineItem;

  it("reads unknown, not $0.00, when every line is unknown", () => {
    render(<LineItems items={[line(null, "get requests"), line(null, "put requests")]} />);
    expect(screen.getByTestId("line-items-total")).toHaveTextContent("Unknown");
    expect(screen.getByText("2 items not priced")).toBeInTheDocument();
  });
});

describe("why an item has no price", () => {
  const unpriced = (why: string | null, reason: string | null): LineItem =>
    ({
      address: "aws_instance.api",
      component_id: "instance_hours",
      description: "instance hours",
      quantity: 730,
      unit: "hour",
      unit_price: null,
      monthly: null,
      category: "fixed",
      sku: null,
      snapshot_id: null,
      sources: {},
      rule_id: null,
      state: "unpriced",
      reason,
      why,
    }) satisfies LineItem;

  it("shows the server's plain sentence, not the engine reason", () => {
    render(
      <LineItems
        items={[
          unpriced(
            "AWS prices have not been downloaded yet.",
            "price_not_found: AmazonEC2 {} in ap-south-1",
          ),
        ]}
      />,
    );
    expect(screen.getByText("AWS prices have not been downloaded yet.")).toBeInTheDocument();
    expect(screen.queryByText(/price not found/)).not.toBeInTheDocument();
  });

  it("explains a resource with no line items", () => {
    render(
      <LineItems
        items={[]}
        note={{
          address: "aws_thing.x",
          component_id: null,
          code: "not_in_catalog",
          message: "Stackweight does not price this kind of resource yet.",
          usage_keys: [],
        }}
      />,
    );
    expect(
      screen.getByText("Not priced. Stackweight does not price this kind of resource yet."),
    ).toBeInTheDocument();
  });
});

describe("scan history totals", () => {
  it("reads Unknown or says what is missing instead of $0 for unpriced scans", async () => {
    const { HistoryList } = await import("@/components/history/HistoryList");
    const { mockProjects, mockScans } = await import("@/lib/mocks/projects");
    const { renderWithClient } = await import("./../render");
    const done = mockScans.find((s) => s.status === "done");
    const project = mockProjects[0];
    if (!done || !project) throw new Error("the mocks have a done scan");
    const row = (id: string, number: number, monthly: number, unpriced: number) => ({
      kind: "scan" as const,
      scan: { ...done, id, number, monthly, unpriced, parents: [], live: false },
      headline: "",
      total_usd: monthly,
      delta_usd: null,
      comparison: "none" as const,
    });
    renderWithClient(
      <HistoryList
        base="/o/p/x"
        project={project}
        rows={[row("a", 3, 0, 10), row("b", 2, 883, 7), row("c", 1, 400, 0)]}
        branches={[]}
        scans={[]}
        needs={null}
      />,
    );
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("10 items not priced")).toBeInTheDocument();
    expect(screen.getByText("7 items not priced")).toBeInTheDocument();
    expect(screen.queryByText("$0")).not.toBeInTheDocument();
  });
});

describe("prices still downloading", () => {
  it("names providers whose first download is running", async () => {
    const { downloadingNote } = await import("@/lib/prices");
    const snap = (status: "building" | "active") => ({
      id: status,
      provider: "aws",
      status,
      source: "fetch",
      started_at: "2026-12-23T00:00:00Z",
      activated_at: null,
      row_count: 0,
    });
    expect(
      downloadingNote([
        { provider: "aws", active: null, latest: snap("building") },
        { provider: "azure", active: snap("active"), latest: snap("building") },
        { provider: "gcp", active: null, latest: null },
      ]),
    ).toBe("AWS prices are still downloading. The totals update by themselves when they finish.");
    expect(downloadingNote([{ provider: "aws", active: snap("active"), latest: null }])).toBeNull();
  });
});

describe("coverage reasons", () => {
  it("lists one row per reason with the items it covers", async () => {
    const { WhyUnpriced } = await import("@/components/coverage/CoverageScreen");
    const note = (address: string, message: string) => ({
      address,
      component_id: "cpu_credits",
      code: "usage_not_set" as const,
      message,
      usage_keys: [],
    });
    const credits = "Needs a usage figure to be priced: cpu credit vcpu hours per month.";
    render(
      <WhyUnpriced
        notes={[
          note("aws_instance.api[0]", credits),
          note("aws_instance.api[1]", credits),
          note("aws_s3_bucket.uploads", "Needs a usage figure to be priced: stored bytes."),
        ]}
      />,
    );
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText(credits)).toBeInTheDocument();
    expect(
      screen.getByText("aws_instance.api[0] · cpu credits, aws_instance.api[1] · cpu credits"),
    ).toBeInTheDocument();
  });
});
