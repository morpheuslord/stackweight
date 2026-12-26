import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Say } from "@/components/compare/PriceTab";
import type { Change } from "@/lib/api/types";

const SIDE = { total_usd: 74, coverage: 0.5, resources: 2, unpriced: ["events"], frameworks: [] };

const CHANGE: Change = {
  before: { ...SIDE, coverage: 1, resources: 1, unpriced: [] },
  after: SIDE,
  delta_usd: 0,
  same_inputs: true,
  steps: [],
  resources: [],
  deployments: [],
  scenes: [],
  match: { matched: 1, renamed: 0, only_before: 0, only_after: 1 },
  summary: "",
  not_known: ["events"],
  missing_prices: [{ provider: "aws", service: "AmazonKinesis", charges: 1 }],
  grouped: false,
};

describe("a comparison with something that has no price", () => {
  it("says the cost is not known and which price list is missing", () => {
    const { container } = render(<Say change={CHANGE} />);
    expect(container.textContent).toContain(
      "The cost of this change is not known: events has no known price.",
    );
    expect(container.textContent).toContain("No price list here holds AmazonKinesis (AWS)");
  });

  it("still says so when nothing differs", () => {
    const same = { ...CHANGE, not_known: [], missing_prices: [] };
    const { container } = render(<Say change={same} />);
    expect(container.textContent).toBe("Nothing differs between these two scans.");
  });
});
