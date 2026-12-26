import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ClassSuggestionCard } from "@/components/inspector/ClassSuggestionCard";
import { LoadTable } from "@/components/inspector/LoadTable";
import { ScenarioBar } from "@/components/scenarios/ScenarioBar";
import { toBaseline } from "@/lib/api/http-source";
import type { Bottleneck, DimensionLoad } from "@/lib/api/types";
import { capacityText } from "@/lib/benchmarks/format";
import { flowText } from "@/lib/dimensions";
import { baseline, evaluation, graph } from "../fixtures";

/** Names of the engine that a reader of the page has no use for. */
const ENGINE = /[a-z0-9]_[a-z0-9]|assessable|unbounded/;

const [row] = evaluation.load.resources["aws_db_instance.main"]?.dimensions ?? [];
const [top] = evaluation.load.bottlenecks;

describe("limits in plain words", () => {
  it("names each limit of the load table, and says when a limit is not known", () => {
    const some = row as DimensionLoad;
    render(
      <LoadTable
        dimensions={[
          { ...some, dimension: "cpu_ms_per_s", utilisation: 0.4 },
          { ...some, dimension: "db_write_per_s", utilisation: null, capacity: null },
        ]}
        selected={null}
        onSelect={vi.fn()}
      />,
    );
    const table = screen.getByRole("table");
    expect(within(table).getByRole("button", { name: "CPU" })).toBeVisible();
    expect(within(table).getByRole("button", { name: "DB writes/s" })).toBeVisible();
    expect(within(table).getByText("limit not known")).toBeVisible();
    expect(table.textContent).not.toMatch(ENGINE);
    expect(screen.getByRole("meter")).toHaveAccessibleName("CPU used at peak");
  });

  it.each([
    [2.08, "208%"],
    [null, "over its limit"],
  ])("names the first bottleneck above the map (%s)", (utilisation, said) => {
    const first: Bottleneck = { ...(top as Bottleneck), dimension: "cpu_ms_per_s", utilisation };
    const { container } = render(
      <ScenarioBar
        scenarios={[baseline]}
        scenarioId={baseline.id}
        onScenario={vi.fn()}
        compareWith={null}
        onCompare={vi.fn()}
        evaluation={{ ...evaluation, load: { ...evaluation.load, bottlenecks: [first] } }}
        view={graph}
        pending={false}
        dirty={false}
        canSave={false}
        unknownCount={0}
        onOpenCoverage={vi.fn()}
        onSaveAs={vi.fn()}
        onReset={vi.fn()}
      />,
    );
    expect(container).toHaveTextContent(`CPU, ${said}`);
    expect(container.textContent).not.toMatch(ENGINE);
  });

  it("names the limit a bigger class is chosen for, and the one on a project's card", () => {
    const { container } = render(
      <ClassSuggestionCard
        suggestion={
          {
            address: "aws_db_instance.main",
            attribute: "instance_class",
            dimension: "db_write_per_s",
            reason: null,
            target_util: 0.7,
            suggested: {
              instance_class: "db.m6g.large",
              capacity: 1200,
              util_peak: 0.6,
              monthly: 120,
              delta: 60,
            },
            options: [],
          } as unknown as Parameters<typeof ClassSuggestionCard>[0]["suggestion"]
        }
        canApply
        onApply={vi.fn()}
      />,
    );
    expect(container).toHaveTextContent("DB writes/s");
    expect(container.textContent).not.toMatch(ENGINE);
    const card = toBaseline({
      monthly_usd: "10",
      top_bottleneck: {
        address: "aws_db_instance.main",
        dimension: "db_write_per_s",
        util_peak: 2,
      },
      hidden_items: [],
    } as unknown as Parameters<typeof toBaseline>[0]);
    expect(card?.first_bottleneck?.detail).toBe("DB writes/s at 200% at peak");
  });
});

describe("what a link carries", () => {
  it("names the operation, and writes bytes as a size", () => {
    expect(flowText(62.5, "db_read")).toBe("62.5 DB reads/s");
    expect(flowText(8.33, "queue_message")).toBe("8.33 messages/s");
    expect(flowText(1_883_333, "bytes_out")).toBe("1.9 MB/s out");
    expect(flowText(388, "cpu_ms")).toBe("388 ms/s CPU time");
    expect(flowText(3, "custom:thumb_made")).toBe("3 thumb made/s");
  });

  it("writes a capacity in bytes as a size", () => {
    expect(capacityText({ capacity: 18.75e9, unit: "B/s" })).toBe("18.8 GB/s");
    expect(capacityText({ capacity: 3000, unit: "ops/s" })).toBe("3,000 ops/s");
  });
});
