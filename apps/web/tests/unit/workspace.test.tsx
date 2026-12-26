import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ChartsDock } from "@/components/charts/ChartsDock";
import { DriversPanel } from "@/components/drivers/DriversPanel";
import { Inspector } from "@/components/inspector/Inspector";
import { Workspace } from "@/components/workspace/Workspace";
import { ApiError } from "@/lib/api/errors";
import { api } from "@/lib/api/source";
import { parse, readDrivers } from "@/lib/definitions/yamlDoc";
import { mockDefinitionYaml } from "@/lib/mocks/definitions";
import { baseline, evaluate, evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

vi.mock("@/components/charts/EChart", () => ({
  EChart: ({ title }: { title: string }) => <figure aria-label={title} />,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

describe("inspector", () => {
  const noop = () => undefined;

  it("every attribute renders with its source badge", async () => {
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_db_instance.main"
        overrides={{}}
        canEdit
        onOverride={noop}
        onToggle={noop}
      />,
    );
    await userEvent.click(screen.getByRole("tab", { name: "Attributes" }));
    const db = graph.resources.find((r) => r.address === "aws_db_instance.main");
    for (const [name, value] of Object.entries(db?.attributes ?? {})) {
      // Rows read in words; the code's own name is the hover text.
      const row = screen.getByTitle(name).parentElement as HTMLElement;
      expect(within(row).getByText(value.source)).toBeInTheDocument();
    }
  });

  it("instance type picker lists catalog options", async () => {
    const onOverride = vi.fn();
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_db_instance.main"
        overrides={{}}
        canEdit
        onOverride={onOverride}
        onToggle={noop}
      />,
    );
    await userEvent.click(screen.getByRole("tab", { name: "Attributes" }));
    const picker = await screen.findByRole("combobox", { name: "Instance class" });
    expect(
      within(picker)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["db.t3.medium", "db.m6g.large", "db.r6g.large"]);
    await userEvent.selectOptions(picker, "db.r6g.large");
    expect(onOverride).toHaveBeenCalledWith(
      "aws_db_instance.main",
      "instance_class",
      "db.r6g.large",
    );
  });

  it("why tree expands to driver values and benchmark source", async () => {
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_db_instance.main"
        overrides={{}}
        canEdit
        onOverride={noop}
        onToggle={noop}
      />,
    );
    await userEvent.click(screen.getByRole("tab", { name: "Why" }));
    const tree = screen.getByRole("list", { name: "Derivation of writes/s" });
    expect(within(tree).getByText(/pgbench, db.t3.medium/)).toBeInTheDocument();
    const [action] = within(tree).getAllByRole("button", { name: /send_message\s*=/ });
    if (!action) throw new Error("no send_message node");
    if (action.getAttribute("aria-expanded") === "false") await userEvent.click(action);
    expect(within(tree).getByText("messages_per_user")).toBeInTheDocument();
  });

  it("toggle off greys the node and removes its cost", async () => {
    const onToggle = vi.fn();
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={evaluation}
        address="aws_nat_gateway.main"
        overrides={{}}
        canEdit
        onOverride={noop}
        onToggle={onToggle}
      />,
    );
    await userEvent.click(screen.getByRole("switch", { name: "Included" }));
    expect(onToggle).toHaveBeenCalledWith("aws_nat_gateway.main", false);
    const off = evaluate({ toggles: { "aws_nat_gateway.main": false } });
    renderWithClient(
      <Inspector
        view={graph}
        evaluation={off}
        address="aws_nat_gateway.main"
        overrides={{}}
        canEdit
        onOverride={noop}
        onToggle={onToggle}
      />,
    );
    expect(screen.getByRole("switch", { name: "Excluded" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    await userEvent.click(screen.getAllByRole("tab", { name: "Cost" }).at(-1) as HTMLElement);
    expect(screen.getByText("Monthly cost, $0")).toBeInTheDocument();
  });
});

describe("drivers panel", () => {
  const drivers = readDrivers(parse(mockDefinitionYaml));

  it("driver inputs come from the definition set", () => {
    renderWithClient(
      <DriversPanel
        drivers={drivers}
        inputs={baseline.load_inputs}
        load={evaluation.load}
        definitionsHref="#"
        definitionLabel="Dating app v3"
        onDriver={vi.fn()}
        onLoad={vi.fn()}
      />,
    );
    expect(screen.getByLabelText("users")).toHaveValue("1000");
    expect(screen.getByLabelText("messages per user")).toHaveValue("1");
    expect(screen.getByLabelText("Peak factor")).toHaveValue("2");
  });

  it("rate slider is logarithmic and shows the per-second value", () => {
    const onDriver = vi.fn();
    renderWithClient(
      <DriversPanel
        drivers={drivers}
        inputs={baseline.load_inputs}
        load={evaluation.load}
        definitionsHref="#"
        definitionLabel="v3"
        onDriver={onDriver}
        onLoad={vi.fn()}
      />,
    );
    const slider = screen.getByRole("slider", { name: "messages per user, logarithmic scale" });
    expect(slider).toHaveAttribute("aria-valuetext", "1 per users per second");
    expect(screen.getByTestId("per-second-messages_per_user")).toHaveTextContent(
      "Total 1,000 per second",
    );
    // The slider midpoint of 0.01..100 is 1 on a log scale, not 50.
    expect(slider).toHaveValue("500");
  });
});

describe("charts dock", () => {
  it('sweep chart shows "Calculating…" while sweep_status is pending', () => {
    const pending = { ...evaluation, sweep_status: "pending" as const };
    renderWithClient(
      <ChartsDock evaluation={pending} view={graph} comparison={null} onClose={vi.fn()} />,
    );
    expect(screen.getByText("Calculating…")).toBeInTheDocument();
    expect(
      screen.getByRole("figure", { name: "Which driver loads which resource" }),
    ).toBeInTheDocument();
  });
});

describe("workspace", () => {
  it("a failed evaluation shows the error with Try again instead of spinning", async () => {
    const stopped =
      "The calculation stopped unexpectedly. Try again; if it keeps happening, check the server's memory.";
    const spy = vi.spyOn(api, "evaluate").mockRejectedValueOnce(
      new ApiError({
        type: "about:blank",
        title: "Service unavailable",
        status: 503,
        detail: stopped,
      }),
    );
    const user = userEvent.setup();
    try {
      renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
      const alert = await screen.findByRole("alert", {}, { timeout: 3000 });
      expect(alert).toHaveTextContent(stopped);
      await user.click(within(alert).getByRole("button", { name: "Try again" }));
      await waitFor(
        () => {
          expect(screen.getByTestId("monthly-total")).toHaveTextContent("$897");
        },
        { timeout: 3000 },
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    } finally {
      spy.mockRestore();
    }
  });

  it("renders the baseline and dims then updates after a driver edit", async () => {
    renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
    await waitFor(
      () => {
        expect(screen.getByTestId("monthly-total")).toHaveTextContent("$897");
      },
      { timeout: 3000 },
    );
    expect(screen.getByRole("heading", { name: "db primary" })).toBeInTheDocument();
    const users = screen.getByLabelText("users");
    await userEvent.clear(users);
    await userEvent.type(users, "2000");
    await waitFor(
      () => {
        expect(screen.getByTestId("monthly-total").textContent).not.toBe("$897");
      },
      { timeout: 3000 },
    );
    expect(screen.getByRole("button", { name: "Discard changes" })).toBeInTheDocument();
  });

  it("peak factor changes bottlenecks but not monthly total", async () => {
    renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
    await waitFor(
      () => {
        expect(screen.getByTestId("monthly-total")).toHaveTextContent("$897");
      },
      { timeout: 3000 },
    );
    const first = () => screen.getByText(/db primary writes\/s,/).closest("span") as HTMLElement;
    expect(first()).toHaveTextContent(/db primary writes\/s, 208%/);
    const peak = screen.getByLabelText("Peak factor");
    await userEvent.clear(peak);
    await userEvent.type(peak, "3");
    await waitFor(
      () => {
        expect(first()).toHaveTextContent(/db primary writes\/s, 313%/);
      },
      { timeout: 3000 },
    );
    expect(screen.getByTestId("monthly-total")).toHaveTextContent("$897");
  });

  it("viewer edits evaluate inline and show the not-saved banner", async () => {
    renderWithClient(<Workspace org="atlas-team" slug="analytics-gcp" scanId="scan_14" />);
    expect(
      await screen.findByText("Changes are not saved. You have view access."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save as scenario" })).not.toBeInTheDocument();
  });

  it("gives a scenario another name and keeps the edits that aren't saved yet", async () => {
    const user = userEvent.setup();
    renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
    const picker = await screen.findByRole("combobox", { name: "Scenario" }, { timeout: 3000 });
    expect(screen.queryByRole("button", { name: "Rename scenario" })).not.toBeInTheDocument();
    await screen.findByRole("option", { name: "db.r6g.large" }, { timeout: 3000 });
    await user.selectOptions(picker, "scn_r6g");
    const before = (await api.scenarios("scan_14")).find((s) => s.id === "scn_r6g");
    const peak = await screen.findByLabelText("Peak factor", {}, { timeout: 3000 });
    await user.clear(peak);
    await user.type(peak, "4");
    await user.click(await screen.findByRole("button", { name: "Rename scenario" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename db.r6g.large" });
    const name = within(dialog).getByLabelText("Name");
    await user.clear(name);
    await user.click(within(dialog).getByRole("button", { name: "Rename" }));
    expect(within(dialog).getByText("Give it a name.")).toBeInTheDocument();
    await user.type(name, "Bigger database");
    await user.click(within(dialog).getByRole("button", { name: "Rename" }));
    expect(await screen.findByRole("option", { name: /^Bigger database/ })).toBeInTheDocument();
    const stored = (await api.scenarios("scan_14")).find((s) => s.id === "scn_r6g");
    expect(stored).toMatchObject({ name: "Bigger database", load_inputs: before?.load_inputs });
    expect(screen.getByRole("button", { name: "Save changes" })).toBeInTheDocument();
    if (stored && before) await api.saveScenario(stored, before);
  });

  it("a save refused because someone else saved first offers both versions", async () => {
    const user = userEvent.setup();
    renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
    const picker = await screen.findByRole("combobox", { name: "Scenario" }, { timeout: 3000 });
    await screen.findByRole("option", { name: "db.r6g.large" }, { timeout: 3000 });
    await user.selectOptions(picker, "scn_r6g");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Delete scenario" })).toBeInTheDocument();
    });

    // Someone else saves the same scenario while this page holds the older version.
    const theirs = (await api.scenarios("scan_14")).find((s) => s.id === "scn_r6g");
    if (!theirs) throw new Error("fixture scenario missing");
    await api.saveScenario(theirs, { ...theirs, name: "db.r6g.large (Asha)" });

    const peak = await screen.findByLabelText("Peak factor", {}, { timeout: 3000 });
    await user.clear(peak);
    await user.type(peak, "3");
    await user.click(await screen.findByRole("button", { name: "Save changes" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Someone else saved");
    expect(alert).toHaveTextContent("db.r6g.large (Asha)");

    await user.click(within(alert).getByRole("button", { name: "Save mine over it" }));
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Discard changes" })).not.toBeInTheDocument();
    const stored = (await api.scenarios("scan_14")).find((s) => s.id === "scn_r6g");
    expect(stored?.load_inputs.peak_factor).toBe(3);
  });

  it("keeping their version drops the local edits", async () => {
    const user = userEvent.setup();
    renderWithClient(<Workspace org="atlas-team" slug="dating-app" scanId="scan_14" />);
    const picker = await screen.findByRole("combobox", { name: "Scenario" }, { timeout: 3000 });
    await screen.findByRole("option", { name: "Launch week, 5,000 users" }, { timeout: 3000 });
    await user.selectOptions(picker, "scn_launch");
    await screen.findByRole("button", { name: "Delete scenario" });

    const theirs = (await api.scenarios("scan_14")).find((s) => s.id === "scn_launch");
    if (!theirs) throw new Error("fixture scenario missing");
    await api.saveScenario(theirs, { ...theirs, name: "Launch week (edited)" });

    const peak = await screen.findByLabelText("Peak factor", {}, { timeout: 3000 });
    await user.clear(peak);
    await user.type(peak, "4");
    await user.click(await screen.findByRole("button", { name: "Save changes" }));
    const alert = await screen.findByRole("alert");
    await user.click(within(alert).getByRole("button", { name: "Keep their version" }));

    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Discard changes" })).not.toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Launch week (edited)" })).toBeInTheDocument();
  });
});
