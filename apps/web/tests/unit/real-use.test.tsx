import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { DriverInput } from "@/components/drivers/DriverInput";
import { LoadTable } from "@/components/inspector/LoadTable";
import { ProjectStats } from "@/components/project/ProjectStats";
import { orgTabs } from "@/components/shell/AppHeader";
import type { CreatedAgentKey, DimensionLoad, Evaluation, Project } from "@/lib/api/types";
import { plain } from "@/lib/summary";
import { accessSummary } from "@/lib/summary/access";
import { divisionSummary } from "@/lib/summary/division";
import { evaluation, graph } from "../fixtures";

/** What a team met in a day of using the app, each kept from coming back. */

const baseline: NonNullable<Project["baseline"]> = {
  monthly: 0,
  range: { low: 0, high: 0 },
  coverage: 0,
  unpriced: 4,
  assumed: 0,
  first_bottleneck: null,
  hidden_monthly: 0,
};

describe("the overview", () => {
  it("draws no range around a total that isn't known, and claims nothing about the load", () => {
    render(<ProjectStats baseline={baseline} coverageHref="/c" />);
    expect(screen.queryByText(/if usage runs low/)).not.toBeInTheDocument();
    expect(screen.getByText("Not known")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See what to fill in" })).toBeInTheDocument();
  });

  it("draws the range when usage moves the total", () => {
    render(<ProjectStats baseline={{ ...baseline, monthly: 5, range: { low: 2, high: 9 } }} />);
    expect(screen.getByText("$2 if usage runs low")).toBeInTheDocument();
  });
});

describe("a driver", () => {
  it("is shown in the unit it is written in", () => {
    const driver = { name: "orders", kind: "rate", per: "user", every: "day", value: 3 } as const;
    render(<DriverInput driver={driver} value={3} perSecond={null} onChange={() => undefined} />);
    expect(screen.getByText("a day")).toBeInTheDocument();
  });
});

describe("limits", () => {
  it("carry their unit", () => {
    const limit = (dimension: string, unit: string, demand_peak: number): DimensionLoad => ({
      dimension,
      unit,
      demand_expected: demand_peak,
      demand_peak,
      capacity: null,
      utilisation: null,
      benchmark: null,
      reason: null,
      trace: null,
    });
    render(
      <LoadTable
        dimensions={[
          limit("network_bps", "B/s", 688_932),
          limit("cpu_ms_per_s", "ms/s", 1200),
          limit("db_read_per_s", "ops/s", 62.5),
        ]}
        selected={null}
        onSelect={() => undefined}
      />,
    );
    for (const text of ["689 KB/s", "1,200 ms/s", "62.5"])
      expect(screen.getByRole("cell", { name: text })).toBeInTheDocument();
  });
});

describe("a new key", () => {
  const key = (scopes: CreatedAgentKey["scopes"]) =>
    ({ name: "k", key: "swk_x", expires_at: "2027-01-01T00:00:00Z", scopes }) as CreatedAgentKey;

  it("for the scanner alone says where the scanner reads it", () => {
    render(<NewKeyNotice created={key(["security.scan"])} />);
    expect(screen.getByText("SCANNER_KEYS")).toBeInTheDocument();
    expect(screen.queryByText("STACKWEIGHT_AGENT_KEY")).not.toBeInTheDocument();
  });

  it("for a build says how a build uses it", () => {
    render(<NewKeyNotice created={key(["scan.submit", "results.read"])} />);
    expect(screen.getByText("STACKWEIGHT_AGENT_KEY")).toBeInTheDocument();
  });
});

describe("a member's tabs", () => {
  it("leave out the pages only owners and admins can open", () => {
    const labels = (manages: boolean) => orgTabs("o", "/o/projects", manages).map((t) => t.label);
    expect(labels(false)).toEqual(["Projects", "Members", "Teams"]);
    expect(labels(true)).toContain("Settings");
  });
});

describe("summaries", () => {
  it("say once what one rule blocks for several servers", () => {
    const servers = graph.resources.filter((r) => r.type === "aws_instance").slice(0, 3);
    const base = evaluation.access[0];
    if (!base || servers.length < 3) throw new Error("the fixture has too few servers");
    const access = servers.map((s) => ({
      ...base,
      source: s.address,
      network: "no" as const,
      reason: "the database's group lets only the web tier in",
    }));
    const blocked = accessSummary(graph, { ...evaluation, access }).sections.find(
      (s) => s.title === "Steps the rules block",
    );
    expect(blocked?.points).toHaveLength(1);
    expect(plain(blocked?.points[0]?.text ?? [])).toMatch(/and 2 more like it cannot reach/);
  });

  it("share out the cost before free allowances, so no share passes 100%", () => {
    const less: Evaluation = {
      ...evaluation,
      estimate: { ...evaluation.estimate, total_monthly: evaluation.estimate.total_monthly / 4 },
    };
    const text = divisionSummary(graph, less)
      .sections.flatMap((s) => s.points.map((p) => plain(p.text)))
      .join(" ");
    for (const [, share] of text.matchAll(/\((\d+)%\)/g)) expect(Number(share)).toBeLessThan(101);
  });
});
