import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ReviewSections } from "@/components/coverage/ReviewSections";
import type { Estimate, LineItem, UnknownItem, UnpricedNote } from "@/lib/api/types";
import { blocksPrice, figureName, review, shortAddress } from "@/lib/review";
import { evaluation } from "../../fixtures";

const line = (address: string, monthly: number | null, key?: string): LineItem => ({
  address,
  component_id: "requests",
  description: "requests",
  quantity: null,
  unit: "request",
  unit_price: null,
  monthly,
  category: "usage",
  sku: null,
  snapshot_id: null,
  sources: { instance_type: monthly === null ? "unknown" : "code" },
  rule_id: null,
  state: "priced",
  reason: null,
  why: null,
  worked_out:
    key && monthly !== null
      ? {
          low: monthly / 2,
          high: monthly * 2,
          figures: [
            { key, value: 100, low: 50, high: 200, reason: "Assumed", reference: "https://x.dev" },
          ],
        }
      : null,
});
const note = (address: string, more: Partial<UnpricedNote> = {}): UnpricedNote => ({
  address,
  component_id: null,
  code: "not_in_catalog",
  message: "Stackweight does not price this kind of resource yet.",
  usage_keys: [],
  ...more,
});
const value = (id: string, more: Partial<UnknownItem> = {}): UnknownItem => ({
  id,
  group: "variable",
  address: null,
  attribute: null,
  variable: id,
  readers: ["aws_instance.api"],
  read_by: "price",
  title: `var.${id}`,
  detail: "variable has no value",
  fill: { label: id, unit: null, kind: "text" },
  rescan_hint: null,
  ...more,
});
const UNREAD = "2 of type foo_bar not counted: this version does not read that provider";
const estimate: Estimate = {
  ...evaluation.estimate,
  line_items: [
    line("aws_sns_topic.a", 3, "requests_per_month"),
    line("module.x.aws_sns_topic.b[0]", 4, "requests_per_month"),
    line("aws_macie2_account.m", 90, "monitored_buckets"),
    line("aws_instance.api", null),
  ],
  unpriced_notes: [
    note("aws_new_thing.a"),
    note("aws_new_thing.b"),
    note("aws_known_missing.c"),
    note("aws_instance.api", { code: "value_unknown", message: "It has no value in the code." }),
    note("aws_s3_bucket.b", { code: "usage_not_set", usage_keys: ["stored_bytes"] }),
  ],
  coverage: {
    ...evaluation.estimate.coverage,
    left_out: [
      { what: "foo_bar", count: 2, reason: UNREAD, file: "main.tf", line: 3 },
      { what: "aws_known_missing", count: 1, reason: "This version does not map it." },
    ],
  },
};
const items: UnknownItem[] = [
  value("most", { read_by: "capacity", readers: ["aws_autoscaling_group.g"] }),
  value("size"),
  value("client_name", { group: "other", read_by: null, readers: [], fill: null }),
  value("w1", { group: "note", variable: null, read_by: null, detail: UNREAD, fill: null }),
  value("w2", { group: "note", variable: null, read_by: null, detail: "A file twice", fill: null }),
];

describe("review", () => {
  const found = review(items, estimate);

  it("has one row for each figure, the missing one first and then the dearest", () => {
    expect(found.figures.map((f) => [f.key, f.uses.length, f.monthly])).toEqual([
      ["stored_bytes", 1, null],
      ["monitored_buckets", 1, 90],
      ["requests_per_month", 2, 7],
    ]);
  });

  it("shows nothing twice", () => {
    expect(found.gaps.map((g) => [g.what, g.count])).toEqual([
      ["aws_new_thing", 2],
      ["foo_bar", 2],
      ["aws_known_missing", 1],
    ]);
    expect(found.notes.map((n) => n.detail)).toEqual(["A file twice"]);
  });

  it("counts only what a price or a limit depends on, those that block a price first", () => {
    expect(found.values.map((v) => v.id)).toEqual(["size", "most"]);
    expect(found.values.map((v) => blocksPrice(v, estimate))).toEqual([true, false]);
    expect(found.others).toHaveLength(1);
    expect(found.count).toBe(3 + 2 + 3);
  });

  it("names figures and resources in short words", () => {
    expect(figureName("configuration_items_per_month")).toBe("Configuration items a month");
    expect(figureName("stored_bytes")).toBe("Stored data");
    expect(shortAddress('module.x.aws_sns_topic.b["eu.west"]')).toBe('sns topic b["eu.west"]');
    expect(shortAddress("infra/web.yaml:aws_sqs_queue.Jobs")).toBe("sqs queue Jobs");
  });

  it("has no field and no text where there is nothing to give", () => {
    const { container } = render(
      <ReviewSections review={found} estimate={estimate} values={{}} onChange={vi.fn()} canFill />,
    );
    expect(container).not.toHaveTextContent(/Nothing to fill|variable above|Upload again/);
    expect(screen.getAllByText("Blocks a price")).toHaveLength(1);
    expect(screen.getByText("Sets a limit")).toBeInTheDocument();
    const closed = screen.getByText("Other values the code leaves open (1)").closest("details");
    expect(closed).not.toHaveAttribute("open");
    const figures = screen.getByRole("region", { name: "Usage figures" });
    expect(within(figures).getByLabelText(/^Your figure for each of them/)).toBeInTheDocument();
    expect(within(figures).getByTitle("module.x.aws_sns_topic.b[0]")).toBeInTheDocument();
  });
});
