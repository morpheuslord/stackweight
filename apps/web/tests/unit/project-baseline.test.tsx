import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ProjectTable, bottleneckBand } from "@/components/projects/ProjectTable";
import { toBaseline, toProject } from "@/lib/api/http-source";
import type { Schema } from "@/lib/api/paths";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const summary: Schema<"BaselineSummaryOut"> = {
  scan_id: "s1",
  evaluated_at: "2026-12-20T10:00:00Z",
  monthly_usd: "110.50",
  range_low_usd: "80.0",
  range_high_usd: "140.0",
  hidden_usd: "12.5",
  coverage_score: 0.94,
  unpriced: 2,
  assumed: 3,
  top_bottleneck: { address: "aws_db_instance.main", dimension: "iops", util_peak: 0.72 },
  hidden_items: [
    {
      rule_id: "aws.cross_az_transfer",
      title: "Cross-zone transfer",
      monthly_usd: "9.50",
      partial: true,
      resources: 2,
    },
    {
      rule_id: "aws.cloudwatch_logs",
      title: "CloudWatch log ingestion",
      monthly_usd: null,
      partial: false,
      resources: 1,
    },
  ],
  hidden_count: 3,
};

const out: Schema<"ProjectOut"> = {
  id: "p1",
  org_id: "o1",
  name: "shop",
  slug: "shop",
  created_at: "2026-12-01T00:00:00Z",
  baseline: summary,
  settings: {
    retain_uploads: false,
    apply_free_allowances: true,
    month_hours: 730,
    accept_agent_code: false,
    discounts: {},
    commitments: [],
    display_currency: "USD",
    estimate_month: 1,
  },
  my_role: "viewer",
  my_permissions: ["project.read", "scan.read"],
  created_by: null,
  mine: false,
};

describe("project list baseline from the server", () => {
  it("maps the server summary to the card figures", () => {
    expect(toBaseline(summary)).toEqual({
      monthly: 110.5,
      range: { low: 80, high: 140 },
      coverage: 0.94,
      unpriced: 2,
      assumed: 3,
      first_bottleneck: {
        label: "aws_db_instance.main",
        detail: "iops at 72% at peak",
        util: 0.72,
      },
      hidden_monthly: 12.5,
      hidden_items: [
        {
          rule_id: "aws.cross_az_transfer",
          title: "Cross-zone transfer",
          monthly: 9.5,
          partial: true,
          resources: 2,
        },
        {
          rule_id: "aws.cloudwatch_logs",
          title: "CloudWatch log ingestion",
          monthly: null,
          partial: false,
          resources: 1,
        },
      ],
      hidden_count: 3,
      evaluated_at: "2026-12-20T10:00:00Z",
    });
    expect(toBaseline(null)).toBeNull();
  });

  it("falls back to the monthly total when there is no range", () => {
    const b = toBaseline({
      ...summary,
      range_low_usd: null,
      range_high_usd: null,
      hidden_usd: null,
      top_bottleneck: { address: "q", dimension: null, util_peak: null },
    });
    expect(b?.range).toEqual({ low: 110.5, high: 110.5 });
    expect(b?.hidden_monthly).toBe(0);
    expect(b?.first_bottleneck?.detail).toBe("load at no capacity limit");
  });

  it("bands the top bottleneck by its utilisation", () => {
    expect(bottleneckBand(0.4)).toBe("low");
    expect(bottleneckBand(0.72)).toBe("mid");
    expect(bottleneckBand(1.3)).toBe("high");
    expect(bottleneckBand(null)).toBe("high");
  });

  it("the project card shows the server's estimate, coverage and top bottleneck", () => {
    renderWithClient(<ProjectTable org="acme" projects={[toProject(out)]} />);
    const row = screen.getByRole("link", { name: "shop" }).closest("tr") as HTMLElement;
    const cells = within(row);
    expect(cells.getByText("$111")).toBeInTheDocument();
    expect(cells.getByRole("img", { name: "Coverage 94%" })).toBeInTheDocument();
    expect(cells.getByText("aws_db_instance.main")).toBeInTheDocument();
    expect(cells.getByText("72%")).toHaveClass("t-mid");
    expect(cells.getByText("iops at 72% at peak")).toBeInTheDocument();
  });
});
