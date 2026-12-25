import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ClassSuggestionCard } from "@/components/inspector/ClassSuggestionCard";
import { Inspector } from "@/components/inspector/Inspector";
import { HiddenCosts } from "@/components/project/ProjectStats";
import { BottleneckCell, ScanHistory } from "@/components/project/ScanHistory";
import { saturationText, toClassSuggestion, toScan } from "@/lib/api/adapters";
import type { ClassSuggestion, Project, Schema } from "@/lib/api/types";
import { mockProjects, mockScans } from "@/lib/mocks/projects";
import { familyOf, rankOf, suggestMock } from "@/lib/mocks/suggest";
import { baseline, evaluate, evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

const DB = "aws_db_instance.main";

const option = (over: Partial<ClassSuggestion["options"][number]> = {}) => ({
  instance_class: "db.r6g.large",
  capacity: 8200,
  util_peak: 0.61,
  band: "mid" as const,
  meets_target: true,
  benchmark_id: "pgbench.db.r6g.large",
  monthly: 216,
  delta: 118,
  reason: null,
  ...over,
});

const suggestion = (over: Partial<ClassSuggestion> = {}): ClassSuggestion => ({
  address: DB,
  attribute: "instance_class",
  current_class: "db.t3.medium",
  dimension: "writes/s",
  unit: "writes/s",
  demand_peak: 5000,
  current_capacity: 2400,
  current_util_peak: 2.08,
  current_monthly: 98,
  target: 0.7,
  suggested: option(),
  options: [
    option({
      instance_class: "db.m6g.large",
      capacity: 4800,
      util_peak: 1.04,
      band: "high",
      meets_target: false,
      monthly: 228,
      delta: 130,
    }),
    option(),
    option({
      instance_class: "db.t3.xlarge",
      capacity: null,
      util_peak: null,
      band: "not_assessable",
      meets_target: false,
      monthly: null,
      delta: null,
      reason: "capacity unknown: no benchmark",
    }),
  ],
  reason: null,
  ...over,
});

describe("try a bigger class card", () => {
  it("shows the class, its cost change and the load it would carry", () => {
    renderWithClient(<ClassSuggestionCard suggestion={suggestion()} canApply onApply={vi.fn()} />);
    const card = screen.getByRole("region", { name: "Try a bigger class" });
    expect(within(card).getByRole("heading")).toHaveTextContent("Try db.r6g.large");
    expect(within(card).getByText("+$118/mo")).toHaveClass("up");
    const meter = within(card).getByRole("meter", { name: "writes/s at peak on db.r6g.large" });
    expect(meter).toHaveAttribute("aria-valuetext", "61%");
  });

  it("applies the class as a scenario override", async () => {
    const onApply = vi.fn();
    renderWithClient(<ClassSuggestionCard suggestion={suggestion()} canApply onApply={onApply} />);
    await userEvent.click(screen.getByRole("button", { name: "Apply as a scenario" }));
    expect(onApply).toHaveBeenCalledWith("instance_class", "db.r6g.large");
  });

  it("hides the apply button for people who cannot edit", () => {
    renderWithClient(
      <ClassSuggestionCard suggestion={suggestion()} canApply={false} onApply={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: "Apply as a scenario" })).toBeNull();
  });

  it("compares classes in a table, unknown capacity and price said in words", async () => {
    renderWithClient(<ClassSuggestionCard suggestion={suggestion()} canApply onApply={vi.fn()} />);
    const toggle = screen.getByRole("button", { name: "Compare classes" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const table = screen.getByRole("table", { name: /Classes compared on writes\/s/ });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getByRole("rowheader").textContent)).toEqual([
      "db.t3.mediumnow",
      "db.m6g.large",
      "db.r6g.largesuggested",
      "db.t3.xlarge",
    ]);
    const unknown = rows[3] as HTMLElement;
    expect(within(unknown).getAllByText("unknown")).toHaveLength(3);
    expect(within(unknown).queryByText(/\$0/)).toBeNull();
    expect(within(rows[0] as HTMLElement).getByText("$98")).toBeInTheDocument();
    expect(within(rows[0] as HTMLElement).getByText("208%")).toHaveClass("t-high");
    expect(within(rows[1] as HTMLElement).getByText("+$130")).toHaveClass("up");
    expect(within(rows[2] as HTMLElement).getByText("61%")).toHaveClass("t-mid");
  });

  it("never shows an unknown price as $0", () => {
    const unpriced = option({ monthly: null, delta: null });
    renderWithClient(
      <ClassSuggestionCard
        suggestion={suggestion({ suggested: unpriced, options: [unpriced] })}
        canApply
        onApply={vi.fn()}
      />,
    );
    expect(screen.getByText("price unknown")).toBeInTheDocument();
    expect(screen.getByText(/No price was found for db.r6g.large/)).toBeInTheDocument();
    expect(screen.queryByText(/\$0/)).toBeNull();
  });

  it("says why when nothing is suggested", () => {
    const reason =
      "No benchmark or published size gives the writes/s capacity of a bigger instance_class, so none is suggested.";
    renderWithClient(
      <ClassSuggestionCard
        suggestion={suggestion({ suggested: null, options: [], reason })}
        canApply
        onApply={vi.fn()}
      />,
    );
    expect(screen.getByRole("heading")).toHaveTextContent("No bigger class suggested");
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Compare classes" })).toBeNull();
  });
});

describe("inspector suggestion", () => {
  it("shows the card for the first bottleneck and applies the class", async () => {
    const onOverride = vi.fn();
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address={DB}
        overrides={{}}
        canEdit
        onOverride={onOverride}
        onToggle={vi.fn()}
        scanId="scan_14"
        input={baseline}
      />,
    );
    const card = await screen.findByRole(
      "region",
      { name: "Try a bigger class" },
      { timeout: 4000 },
    );
    expect(within(card).getByRole("heading")).toHaveTextContent("Try db.r6g.large");
    await userEvent.click(within(card).getByRole("button", { name: "Apply as a scenario" }));
    expect(onOverride).toHaveBeenCalledWith(DB, "instance_class", "db.r6g.large");
  });

  it("does not suggest for a resource with room to spare", () => {
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_s3_bucket.media"
        overrides={{}}
        canEdit
        onOverride={vi.fn()}
        onToggle={vi.fn()}
        scanId="scan_14"
        input={baseline}
      />,
    );
    expect(screen.queryByRole("region", { name: "Try a bigger class" })).toBeNull();
    expect(screen.queryByText("Looking for a bigger class")).toBeNull();
  });
});

describe("mock class suggestion", () => {
  it("picks the cheapest benchmarked class under 70%", () => {
    const s = suggestMock(baseline, baseline.id, graph, DB);
    expect(s.dimension).toBe("writes/s");
    expect(s.current_class).toBe("db.t3.medium");
    expect(s.suggested?.instance_class).toBe("db.r6g.large");
    expect(s.suggested?.util_peak).toBeCloseTo(5000 / 8200, 3);
    expect(s.suggested?.delta).toBeCloseTo(118.08, 2);
    const byName = Object.fromEntries(s.options.map((o) => [o.instance_class, o]));
    expect(byName["db.m6g.large"]?.meets_target).toBe(false);
    expect(byName["db.t3.large"]).toMatchObject({ capacity: null, util_peak: null });
    expect(byName["db.t3.large"]?.monthly).not.toBeNull();
    expect(byName["db.t3.xlarge"]).toMatchObject({ monthly: null, delta: null });
    expect(byName["db.t3.micro"]).toBeUndefined();
  });

  it("follows the scenario: a big enough class needs nothing", () => {
    const input = { ...baseline, overrides: { [DB]: { instance_class: "db.r6g.large" } } };
    const s = suggestMock(input, baseline.id, graph, DB);
    expect(s.suggested).toBeNull();
    expect(s.reason).toMatch(/already at or under the 70% target/);
    expect(evaluate({ overrides: input.overrides }).load.resources[DB]?.peak_utilisation).toBe(
      s.current_util_peak,
    );
  });

  it("explains a resource without a class", () => {
    const s = suggestMock(baseline, baseline.id, graph, "aws_s3_bucket.media");
    expect(s.suggested).toBeNull();
    expect(s.reason).toMatch(/names no instance class/);
  });

  it("orders sizes within a family", () => {
    expect(familyOf("db.r6g.large")).toBe("db.r6g");
    expect(rankOf("db.t3.medium")).toBeLessThan(rankOf("db.t3.large") ?? 0);
    expect(rankOf("t3.2xlarge")).toBeGreaterThan(rankOf("t3.xlarge") ?? 0);
    expect(rankOf("db.t3.metal")).toBeNull();
  });
});

describe("server answers", () => {
  it("maps the class suggestion with money as numbers and unknowns as null", () => {
    const out: Schema<"ClassSuggestion"> = {
      address: DB,
      attribute: "instance_class",
      current_class: "db.t3.medium",
      dimension: "db_write_per_s",
      unit: "ops/s",
      demand_peak: 4000,
      current_capacity: 1920,
      current_util_peak: 2.08,
      current_monthly_usd: "98.00",
      target: 0.7,
      suggested: {
        instance_class: "db.r6g.large",
        capacity: 6500,
        util_peak: 0.61,
        band: "mid",
        meets_target: true,
        benchmark_id: "pgbench",
        monthly_usd: "216.08",
        delta_usd: "118.08",
        reason: null,
      },
      options: [
        {
          instance_class: "db.t3.large",
          capacity: null,
          util_peak: null,
          band: "not_assessable",
          meets_target: false,
          monthly_usd: null,
          delta_usd: null,
        },
      ],
      reason: null,
    };
    const s = toClassSuggestion(out);
    expect(s.current_monthly).toBe(98);
    expect(s.suggested).toMatchObject({ monthly: 216.08, delta: 118.08, band: "mid" });
    expect(s.options[0]).toMatchObject({
      monthly: null,
      delta: null,
      benchmark_id: null,
      reason: null,
    });
    expect(toClassSuggestion({ address: DB, target: 0.7, options: [] })).toMatchObject({
      attribute: null,
      suggested: null,
      current_monthly: null,
      reason: null,
    });
  });

  it("reads each scan's figures and first bottleneck from the summary", () => {
    const base = {
      id: "s1",
      project_id: "p1",
      number: 14,
      name: null,
      display_name: "Scan #14",
      parent_scan_id: null,
      source: "upload" as const,
      status: "done" as const,
      error: null,
      tool_version: null,
      schema_version: null,
      stack_kind: "terraform",
      stats: { resources: 33 },
      created_at: "2026-12-19T09:00:00Z",
      created_by_user_id: null,
      created_by_agent_key_id: null,
      short_id: "9ac41d7",
      message: null,
      branch: "main",
      parents: [],
      tags: [],
      live: false,
      author: null,
      deployments: [],
      base_framework: "terraform" as const,
      total_usd: null,
      holds_users: null,
      counts: { added: null, changed: null, removed: null, resources: 3 },
    };
    const scan = toScan(
      {
        ...base,
        summary: {
          evaluated_at: "2026-12-19T09:01:00Z",
          monthly_usd: "897.40",
          coverage_score: 0.94,
          top_bottleneck: {
            address: DB,
            dimension: "db_write_per_s",
            util_peak: 2.08,
            saturation_scale: 0.48,
          },
          unpriced: 3,
        },
      },
      14,
    );
    expect(scan).toMatchObject({ monthly: 897.4, coverage: 0.94, unpriced: 3 });
    expect(scan.first_bottleneck).toEqual({ label: DB, at: "0.48× load", util: 2.08 });
    expect(toScan(base, 1)).toMatchObject({ monthly: null, unpriced: 0, first_bottleneck: null });
    expect(
      saturationText({
        address: "a",
        dimension: "cpu_ms_per_s",
        util_peak: 0.2,
        saturation_scale: null,
      }),
    ).toBe("cpu_ms_per_s");
    expect(
      saturationText({ address: "a", dimension: null, util_peak: 0.2, saturation_scale: 12.4 }),
    ).toBe("12× load");
  });
});

describe("hidden costs on project home", () => {
  const base = mockProjects[0]?.baseline as NonNullable<Project["baseline"]>;

  it("lists each charge with its amount, unknown in words", () => {
    renderWithClient(<HiddenCosts baseline={base} />);
    const list = screen.getByRole("list", { name: "Hidden costs found" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((i) => i.textContent)).toEqual([
      "Cross-zone transfer$54",
      "NAT gateway processing$38",
      "CloudWatch log ingestion$35",
      "Public IPv4 addresses$4",
      "EBS snapshotsunknown",
    ]);
    expect(screen.getByText("$131")).toBeInTheDocument();
    expect(screen.getByText("Partial: 1 item not priced")).toBeInTheDocument();
  });

  it("marks partial amounts and counts the charges left out", () => {
    renderWithClient(
      <HiddenCosts
        baseline={{
          ...base,
          hidden_monthly: 40,
          hidden_items: [
            { rule_id: "a", title: "Egress", monthly: 40, partial: true, resources: 2 },
          ],
          hidden_count: 4,
        }}
      />,
    );
    expect(screen.getByRole("listitem")).toHaveTextContent("Egressat least $40");
    expect(screen.getByText("and 3 more charges")).toBeInTheDocument();
  });

  it("reads Unknown, not $0, when no charge is priced", () => {
    renderWithClient(
      <HiddenCosts
        baseline={{
          ...base,
          hidden_monthly: 0,
          hidden_items: [
            { rule_id: "a", title: "Egress", monthly: null, partial: false, resources: 1 },
          ],
          hidden_count: 1,
        }}
      />,
    );
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.queryByText("$0")).toBeNull();
  });

  it("says so when no hidden charge was found", () => {
    renderWithClient(
      <HiddenCosts baseline={{ ...base, hidden_monthly: 0, hidden_items: [], hidden_count: 0 }} />,
    );
    expect(screen.getByText(/No charges outside the code were found/)).toBeInTheDocument();
  });
});

describe("bottleneck swatch in scan history", () => {
  it("draws the band swatch and prints the percentage", () => {
    const { container } = renderWithClient(
      <BottleneckCell bottleneck={{ label: "db primary", at: "480 users", util: 2.08 }} />,
    );
    expect(container.querySelector(".swatch.hatch-high")).not.toBeNull();
    expect(screen.getByText("208%")).toHaveClass("t-high");
    expect(screen.getByText("at 480 users")).toBeInTheDocument();
  });

  it("uses the low band pattern under 60% and none when utilisation is not known", () => {
    const { container, rerender } = renderWithClient(
      <BottleneckCell bottleneck={{ label: "api", at: "2,100 users", util: 0.48 }} />,
    );
    expect(container.querySelector(".swatch.hatch-low")).not.toBeNull();
    rerender(<BottleneckCell bottleneck={{ label: "api", at: "cpu" }} />);
    expect(container.querySelector(".swatch")).toBeNull();
    expect(screen.queryByText(/%/)).toBeNull();
  });

  it("shows a swatch per finished scan in the history table", () => {
    const { container } = renderWithClient(
      <ScanHistory base="/atlas-team/p/dating-app" scans={mockScans} baselineId="scan_14" />,
    );
    expect(container.querySelectorAll(".swatch.hatch-high")).toHaveLength(3);
    expect(container.querySelectorAll(".swatch.hatch-low")).toHaveLength(1);
  });
});
