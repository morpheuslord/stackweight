import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { AdminScreen } from "@/components/admin/AdminScreen";
import { BenchmarksScreen } from "@/components/benchmarks/BenchmarksScreen";
import { ClassSuggestionCard } from "@/components/inspector/ClassSuggestionCard";
import { Inspector } from "@/components/inspector/Inspector";
import { OrgScreen } from "@/components/org/OrgScreen";
import { ProjectHome } from "@/components/project/ProjectHome";
import { ProjectsScreen } from "@/components/projects/ProjectsScreen";
import { AccessScreen } from "@/components/settings/AccessScreen";
import { AppHeader } from "@/components/shell/AppHeader";
import { suggestMock } from "@/lib/mocks/suggest";
import { baseline, evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ org: "atlas-team", project: "dating-app" }),
  usePathname: () => "/atlas-team/p/dating-app/benchmarks",
  useSearchParams: () => new URLSearchParams(),
}));

/**
 * axe in jsdom: structure, names, roles and ARIA. Colour contrast needs real layout, so it
 * runs in the Playwright a11y spec, and the token pairs are checked in tokens.test.ts.
 */
async function serious(container: HTMLElement) {
  const result = await axe.run(container, {
    runOnly: {
      type: "tag",
      values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"],
    },
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.html.slice(0, 120)) }));
}

async function check(ui: ReactNode, ready: () => Promise<unknown>) {
  const { container } = renderWithClient(ui);
  await ready();
  expect(await serious(container)).toEqual([]);
}

describe("axe: no serious or critical violations", () => {
  it("app header", async () => {
    await check(<AppHeader />, () => screen.findByRole("link", { name: "Benchmarks" }));
  });

  it("class suggestion card with the classes compared", async () => {
    const suggestion = suggestMock(baseline, baseline.id, graph, "aws_db_instance.main");
    const { container } = renderWithClient(
      <ClassSuggestionCard suggestion={suggestion} canApply onApply={vi.fn()} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Compare classes" }));
    expect(await serious(container)).toEqual([]);
  });

  it("benchmarks screen, library and import preview", async () => {
    const { container } = renderWithClient(<BenchmarksScreen org="atlas-team" slug="dating-app" />);
    await screen.findByRole("table", { name: "Library benchmark entries" });
    await userEvent.click(
      screen.getAllByRole("button", { name: /Show details of/ })[0] as HTMLElement,
    );
    expect(await serious(container)).toEqual([]);
    await userEvent.type(screen.getByLabelText("Resource type"), "aws_db_instance");
    await userEvent.click(screen.getByLabelText("pgbench output"));
    await userEvent.paste("transaction type: <builtin: select only>\ntps = 10.5\n");
    await userEvent.click(screen.getByRole("button", { name: "Read output" }));
    await screen.findByRole("button", { name: "Save 1 entry" });
    expect(await serious(container)).toEqual([]);
  });

  it("instance administration, pricing and users", async () => {
    const { container } = renderWithClient(<AdminScreen />);
    await screen.findByRole("article", { name: "AWS prices" });
    expect(await serious(container)).toEqual([]);
    await userEvent.click(screen.getByRole("tab", { name: "Users" }));
    await screen.findByRole("table", { name: "Users on this instance" });
    expect(await serious(container)).toEqual([]);
  });

  it("projects", async () => {
    await check(<ProjectsScreen org="atlas-team" />, () =>
      screen.findByRole("link", { name: "dating-app" }),
    );
  });

  it("project home", async () => {
    await check(<ProjectHome org="atlas-team" slug="dating-app" />, () =>
      screen.findByRole("heading", { name: "Latest scans" }),
    );
  });

  it("project access", async () => {
    await check(<AccessScreen org="atlas-team" slug="dating-app" />, () =>
      screen.findByRole("table", { name: "Who can use this project" }),
    );
  });

  it("organisation settings", async () => {
    await check(<OrgScreen slug="atlas-team" section="members" />, () =>
      screen.findByRole("table", { name: "Members of the organisation" }),
    );
  });

  it("inspector, whole stack in every view and a selected resource", async () => {
    const { container, rerender } = renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address={null}
        overrides={{}}
        canEdit
        onOverride={vi.fn()}
        onToggle={vi.fn()}
        onSelect={vi.fn()}
        lenses={["load", "cost", "bottlenecks", "division"]}
      />,
    );
    for (const d of container.querySelectorAll("details")) d.open = true;
    expect(await serious(container)).toEqual([]);
    rerender(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_db_instance.main"
        overrides={{}}
        canEdit
        onOverride={vi.fn()}
        onToggle={vi.fn()}
        onSelect={vi.fn()}
        lenses={["load"]}
      />,
    );
    expect(await serious(container)).toEqual([]);
  });
});
