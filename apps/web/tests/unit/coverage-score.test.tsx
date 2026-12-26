import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CoverageScore } from "@/components/coverage/CoverageScore";

const COVERAGE = {
  priced: 3,
  priced_with_assumptions: 3,
  free: 5,
  excluded: 0,
  unpriced: 1,
  total: 12,
  score: 0.82,
  partly_priced: 4,
  charges_without_price: 5,
};

describe("CoverageScore", () => {
  it("names the charges the total leaves out", () => {
    render(<CoverageScore coverage={COVERAGE} />);
    expect(screen.getByRole("heading").textContent).toBe("Coverage 82%");
    expect(
      screen.getByText("5 charges on 4 priced resources without a price, not in the total"),
    ).toBeTruthy();
  });

  it("says nothing of them when there are none", () => {
    render(
      <CoverageScore coverage={{ ...COVERAGE, partly_priced: 0, charges_without_price: 0 }} />,
    );
    expect(screen.queryByText(/not in the total/)).toBeNull();
  });
});
