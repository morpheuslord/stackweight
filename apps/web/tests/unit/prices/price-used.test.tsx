import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { OlderPrices, bytes, unitPrice } from "@/components/admin/PricesPanel";
import { LineItems, lineProvider, priceLink } from "@/components/inspector/LineItems";
import { searchQuery, searchReady } from "@/lib/api/prices-source";
import type { LineItem } from "@/lib/api/types";
import { MOCK_SNAPSHOTS, mockLineSku } from "@/lib/mocks/prices";
import { renderWithClient } from "../../render";

const nat: LineItem = {
  address: "aws_nat_gateway.main",
  component_id: "processing",
  description: "Data processing, push to FCM",
  quantity: 120,
  unit: "GB",
  unit_price: 0.056,
  monthly: 6.72,
  category: "usage",
  sku: "NATB5V3T8Q2K7N9E.JRTCKXETXF",
  snapshot_id: MOCK_SNAPSHOTS.aws,
  sources: {},
  rule_id: null,
  state: "priced",
  reason: null,
  why: null,
};

describe("price used", () => {
  it("shows the row a line was priced with, and links admins to it", async () => {
    renderWithClient(<LineItems items={[nat]} />);
    await userEvent.click(screen.getByText("Price used"));
    const detail = screen.getByText("Price used").closest("details");
    if (!detail) throw new Error("no details");
    expect(await within(detail).findByText("$0.056 per GB")).toBeInTheDocument();
    expect(
      within(detail).getByText("$0.056 per GB Data Processed by NAT Gateways"),
    ).toBeInTheDocument();
    expect(within(detail).getByText("0193e4a1")).toBeInTheDocument();
    const link = await within(detail).findByRole("link", { name: "Open in Prices" });
    expect(link).toHaveAttribute(
      "href",
      `/admin?tab=prices&provider=aws&sku=NATB5V3T8Q2K7N9E.JRTCKXETXF&snapshot=${MOCK_SNAPSHOTS.aws}`,
    );
  });

  it("an unpriced line or one without a SKU shows no price row", () => {
    renderWithClient(
      <LineItems
        items={[
          { ...nat, sku: null },
          { ...nat, component_id: "x", monthly: null },
        ]}
      />,
    );
    expect(screen.queryByText("Price used")).not.toBeInTheDocument();
  });

  it("helpers", () => {
    expect(lineProvider("aws_lb.web")).toBe("aws");
    expect(lineProvider("adjustment.azure")).toBe("azure");
    expect(lineProvider("google_compute_instance.a")).toBe("gcp");
    expect(lineProvider("random_id.x")).toBeNull();
    expect(priceLink("aws", "A B", "mock")).toBe("/admin?tab=prices&provider=aws&sku=A+B");
    expect(mockLineSku("aws_instance", "compute", "t3.large")).toBe("7QX2B8RZ4K9DUM3E.JRTCKXETXF");
    expect(mockLineSku("aws_instance", "nothing", null)).toBeNull();
    expect(bytes(10_737_418_240)).toBe("10 GB");
    expect(bytes(null)).toBe("unknown");
    expect(unitPrice("0.0000012")).toBe("$0.0000012");
    expect(searchReady({ provider: "aws", q: "m6i" })).toBe(false);
    expect(searchReady({ provider: "aws", sku: "X" })).toBe(true);
    expect(searchQuery({ provider: "aws", service: "", region: "ap-south-1" })).toEqual({
      provider: "aws",
      region: "ap-south-1",
    });
  });
});

describe("services that were not read", () => {
  it("says how old their prices are and what went wrong", () => {
    const read_at = "2026-12-19T02:00:00Z";
    renderWithClient(
      <OlderPrices
        services={[
          { service: "AmazonEC2", state: "read", read_at, why: null },
          { service: "AmazonRDS", state: "kept", read_at, why: "answered HTTP 503" },
          { service: "AmazonGone", state: "missing", read_at: null, why: null },
        ]}
      />,
    );
    expect(screen.getByText("2 services were not read in full")).toBeInTheDocument();
    expect(screen.queryByText("AmazonEC2")).not.toBeInTheDocument();
    expect(screen.getByText(/stay in use \(answered HTTP 503\)/)).toBeInTheDocument();
    expect(screen.getByText(/its costs show as unknown/)).toBeInTheDocument();
  });

  it("shows nothing when every service was read", () => {
    renderWithClient(
      <OlderPrices
        services={[{ service: "AmazonEC2", state: "unchanged", read_at: null, why: null }]}
      />,
    );
    expect(screen.queryByText(/not read in full/)).not.toBeInTheDocument();
  });
});
