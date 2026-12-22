import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LineItems } from "@/components/inspector/LineItems";
import type { LineItem } from "@/lib/api/types";
import { costTotal } from "@/lib/format";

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
