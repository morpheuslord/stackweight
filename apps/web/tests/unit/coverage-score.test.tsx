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
  left_out: [],
};

describe("CoverageScore", () => {
  it("names the charges the total leaves out", () => {
    render(<CoverageScore coverage={COVERAGE} />);
    expect(screen.getByRole("heading").textContent).toBe("Coverage 82%");
    expect(
      screen.getByText("5 charges on 4 priced resources without a price, not in the total"),
    ).toBeTruthy();
  });

  it("names what the code asks for that is no resource", () => {
    const left_out = [
      { what: "module network", count: 1, reason: "module source outside stack: ../network" },
      { what: "digitalocean_droplet", count: 3, reason: "this version does not read it" },
    ];
    render(<CoverageScore coverage={{ ...COVERAGE, left_out }} />);
    expect(screen.getByText("Left out: module network and 3 × digitalocean_droplet")).toBeTruthy();
  });

  it("says nothing of them when there are none", () => {
    render(
      <CoverageScore coverage={{ ...COVERAGE, partly_priced: 0, charges_without_price: 0 }} />,
    );
    expect(screen.queryByText(/not in the total/)).toBeNull();
  });
});
