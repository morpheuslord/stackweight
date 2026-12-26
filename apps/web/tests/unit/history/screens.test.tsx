import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ActivateScreen } from "@/components/account/ActivateScreen";
import { AgentScreen } from "@/components/agent/AgentScreen";
import { CompareScreen } from "@/components/compare/CompareScreen";
import { DeploymentsScreen } from "@/components/deployments/DeploymentsScreen";
import { BranchesScreen } from "@/components/history/BranchesScreen";
import { HistoryScreen } from "@/components/history/HistoryScreen";
import { ResourceScreen } from "@/components/history/ResourceScreen";
import { FlowScreen } from "@/components/load/FlowScreen";
import { LoadVersionsScreen } from "@/components/load/LoadVersionsScreen";
import { history } from "@/lib/api/history-source";
import { MOCK_DEVICE_CODE } from "@/lib/api/mock-history";
import { ApiError } from "@/lib/api/errors";
import { mockProjects, mockScans } from "@/lib/mocks/projects";
import { renderWithClient } from "../../render";

const push = vi.fn();
let search = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  useParams: () => ({ org: "atlas-team", project: "dating-app" }),
  usePathname: () => "/atlas-team/p/dating-app/scans",
  useSearchParams: () => new URLSearchParams(search),
}));

const at = { org: "atlas-team", slug: "dating-app" };

const refused = (status: number, detail: string) =>
  new ApiError({ type: "about:blank", title: "No", status, detail });

async function serious(container: HTMLElement) {
  const result = await axe.run(container, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] },
    rules: { "color-contrast": { enabled: false } },
  });
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.html.slice(0, 160)) }));
}

beforeEach(() => {
  search = "";
  push.mockClear();
});
afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("every history screen: structure, names and roles", () => {
  const screens: [string, ReactNode, () => Promise<unknown>, string?][] = [
    ["history", <HistoryScreen key="1" {...at} />, () => screen.findByText("Add the feed service")],
    [
      "branches",
      <BranchesScreen key="2" {...at} />,
      () => screen.findByRole("button", { name: "More for cheaper-media" }),
    ],
    [
      "compare, price",
      <CompareScreen key="3" {...at} />,
      () => screen.findByText("Edited in the code"),
      "from=14&to=21",
    ],
    [
      "compare, resources",
      <CompareScreen key="4" {...at} />,
      () => screen.findByRole("tabpanel"),
      "from=14&to=21&tab=resources",
    ],
    [
      "compare, code",
      <CompareScreen key="5" {...at} />,
      () => screen.findByText(/modules\/data\/main\.tf/),
      "from=14&to=21&tab=code",
    ],
    [
      "compare, load",
      <CompareScreen key="6" {...at} />,
      () => screen.findAllByRole("tabpanel"),
      "from=14&to=21&tab=load",
    ],
    ["deployments", <DeploymentsScreen key="7" {...at} />, () => screen.findByText("reports")],
    [
      "request flow",
      <FlowScreen key="8" {...at} />,
      () => screen.findByRole("region", { name: "Try other numbers" }),
    ],
    [
      "load versions",
      <LoadVersionsScreen key="9" {...at} />,
      () => screen.findByText("Fewer photos per user"),
    ],
    [
      "one resource",
      <ResourceScreen key="a" {...at} />,
      () => screen.findByText("Every change to its price"),
      "address=aws_db_instance.main",
    ],
    ["agent", <AgentScreen key="b" {...at} />, () => screen.findAllByText(/stackweight login/)],
    ["activate", <ActivateScreen key="c" />, () => screen.findByLabelText("Code")],
  ];
  it.each(screens)("%s", async (_name, ui, ready, query = "") => {
    search = query;
    const { container } = renderWithClient(ui);
    await ready();
    await waitFor(() => {
      expect(container.querySelector(".animate-pulse")).toBeNull();
    });
    expect(await serious(container)).toEqual([]);
  });
});

describe("history", () => {
  it("shows what moved the price without an edit, and hides it on request", async () => {
    renderWithClient(<HistoryScreen {...at} />);
    const list = await screen.findByRole("list", { name: "Scans, newest first" });
    const before = within(list).getAllByRole("listitem").length;
    await userEvent.click(screen.getByRole("switch", { name: "Price and load changes" }));
    await waitFor(() => {
      expect(
        within(screen.getByRole("list", { name: "Scans, newest first" })).getAllByRole("listitem")
          .length,
      ).toBeLessThan(before);
    });
  });

  it("shows one branch alone", async () => {
    renderWithClient(<HistoryScreen {...at} />);
    await screen.findByText("Add the feed service");
    await userEvent.selectOptions(screen.getByLabelText("Branch"), "cheaper-media");
    await waitFor(() => {
      expect(screen.queryByText("Add the feed service")).toBeNull();
    });
  });

  it("picks two scans, replaces the older pick and links to the comparison", async () => {
    renderWithClient(<HistoryScreen {...at} />);
    await userEvent.click(await screen.findByLabelText("Pick scan 14 to compare"));
    expect(screen.getByText("Scan #14 picked. Pick one more.")).toBeVisible();
    await userEvent.click(screen.getByLabelText("Pick scan 21 to compare"));
    expect(screen.getByRole("link", { name: "Compare them" })).toHaveAttribute(
      "href",
      "/atlas-team/p/dating-app/compare?from=14&to=21",
    );
    await userEvent.click(screen.getByLabelText("Pick scan 20 to compare"));
    expect(screen.getByRole("link", { name: "Compare them" })).toHaveAttribute(
      "href",
      "/atlas-team/p/dating-app/compare?from=20&to=21",
    );
  });

  it("brings an earlier version back as a new scan after showing what that does", async () => {
    const restore = vi.spyOn(history, "restore");
    renderWithClient(<HistoryScreen {...at} />);
    await userEvent.click(await screen.findByRole("button", { name: "Actions for Scan #17" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Bring this version back" }));
    const dialog = await screen.findByRole("dialog", { name: "Bring a version back" });
    expect(await within(dialog).findByText("Priced with today's prices and load.")).toBeVisible();
    expect(restore).not.toHaveBeenCalled();
    const scans = mockScans.length;
    await userEvent.click(within(dialog).getByRole("button", { name: "Bring scan #17 back" }));
    await waitFor(() => {
      expect(mockScans).toHaveLength(scans + 1);
    });
    expect(restore.mock.lastCall?.slice(2)).toEqual(["main", "Bring back scan #17"]);
  });

  it("says it can't be read and offers to try again", async () => {
    vi.spyOn(history, "history").mockRejectedValue(refused(503, "The database is starting."));
    renderWithClient(<HistoryScreen {...at} />);
    expect(await screen.findByText(/The database is starting/)).toBeVisible();
    expect(screen.getByRole("button", { name: /try again/i })).toBeEnabled();
  });

  it("starts an empty project with one button", async () => {
    vi.spyOn(history, "history").mockResolvedValue({ branches: [], rows: [], next: null });
    renderWithClient(<HistoryScreen {...at} />);
    await userEvent.click(await screen.findByRole("button", { name: "Send the first scan" }));
    expect(await screen.findByRole("dialog", { name: /New scan/ })).toBeVisible();
  });

  it("offers nothing that needs editor access to somebody who can only look", async () => {
    const project = mockProjects.find((p) => p.slug === at.slug);
    if (!project) throw new Error("no project");
    const all = project.my_permissions;
    project.my_permissions = all.filter((p) => p.endsWith(".read"));
    try {
      renderWithClient(<HistoryScreen {...at} />);
      await screen.findByText("Add the feed service");
      expect(screen.queryByRole("button", { name: "New scan" })).toBeNull();
      await userEvent.click(screen.getByRole("button", { name: "Actions for Scan #21" }));
      expect(await screen.findByRole("menuitem", { name: "Open the diagram" })).toBeVisible();
      for (const name of ["Bring this version back", "Tags", "Mark as live", "Delete"])
        expect(screen.queryByRole("menuitem", { name })).toBeNull();
    } finally {
      project.my_permissions = all;
    }
  });
});

describe("compare", () => {
  it("swaps the two sides and turns the difference around", async () => {
    search = "from=14&to=21";
    renderWithClient(<CompareScreen {...at} />);
    await screen.findByText("Edited in the code");
    expect(screen.getAllByText("+$306").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: "Swap the two sides" }));
    expect((await screen.findAllByText("−$306")).length).toBeGreaterThan(0);
    expect(window.location.search).toBe("?from=21&to=14");
  });

  it("asks for the same prices and load when that is switched on", async () => {
    const change = vi.spyOn(history, "change");
    search = "from=14&to=21";
    renderWithClient(<CompareScreen {...at} />);
    await screen.findByText("Edited in the code");
    await userEvent.click(screen.getByRole("switch", { name: "Same prices and load" }));
    await waitFor(() => {
      expect(change).toHaveBeenLastCalledWith("prj_7f3a", "14", "21", true);
    });
  });

  it("waits while the server works it out, then shows the answer by itself", async () => {
    const real = history.change.bind(history);
    const asked = vi.spyOn(history, "change").mockResolvedValueOnce({
      state: "pending",
      job: "j",
      progress: 0.4,
    });
    search = "from=14&to=21";
    renderWithClient(<CompareScreen {...at} />);
    expect(await screen.findByText("Comparing the two scans, 40%")).toBeVisible();
    asked.mockImplementation(real);
    expect(await screen.findByText("Edited in the code")).toBeVisible();
  });

  it("says when a side is gone", async () => {
    search = "from=old-branch&to=21";
    renderWithClient(<CompareScreen {...at} />);
    expect(await screen.findByText(/"old-branch" isn't a scan or a branch/)).toBeVisible();
  });

  it("needs two scans", async () => {
    renderWithClient(<CompareScreen org="atlas-team" slug="storefront" />);
    expect(await screen.findByText("Nothing to compare yet")).toBeVisible();
  });
});

describe("branches", () => {
  it("refuses a name that is taken before the server is asked", async () => {
    const create = vi.spyOn(history, "createBranch");
    renderWithClient(<BranchesScreen {...at} />);
    await userEvent.click(await screen.findByRole("button", { name: "New branch" }));
    const dialog = await screen.findByRole("dialog", { name: "New branch" });
    await userEvent.type(within(dialog).getByLabelText("Name"), "cdk");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create branch" }));
    expect(within(dialog).getByText("cdk is taken. Choose another.")).toBeVisible();
    expect(create).not.toHaveBeenCalled();
  });

  it("doesn't merge until every conflict has an answer", async () => {
    const merge = vi.spyOn(history, "merge");
    renderWithClient(<BranchesScreen {...at} />);
    await userEvent.click(await screen.findByRole("button", { name: "More for cheaper-media" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Merge" }));
    const dialog = await screen.findByRole("dialog", { name: "Merge a branch" });
    expect(await within(dialog).findByText(/Both branches changed one thing/)).toBeVisible();
    const go = within(dialog).getByRole("button", { name: "Merge into main" });
    expect(go).toBeDisabled();
    await userEvent.click(within(dialog).getByRole("radio", { name: /^From cheaper-media/ }));
    expect(await within(dialog).findByText("Everything is settled.")).toBeVisible();
    await waitFor(() => {
      expect(go).toBeEnabled();
    });
    const scans = mockScans.length;
    await userEvent.click(go);
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/atlas-team/p/dating-app/scans");
    });
    expect(merge.mock.lastCall?.[1]).toMatchObject({
      from: "cheaper-media",
      into: "main",
      choices: { base: "theirs" },
    });
    expect(mockScans).toHaveLength(scans + 1);
  });
});

describe("deployments", () => {
  it("shows the live total and keeps copies out of it", async () => {
    renderWithClient(<DeploymentsScreen {...at} />);
    await screen.findByText("Not part of the live total");
    const system = await history.deployments("prj_7f3a");
    const live = system.deployments.filter((d) => d.role === "live");
    const crossing = system.crossings.reduce((a, c) => a + (c.usd ?? 0), 0);
    expect(live.reduce((a, d) => a + (d.usd ?? 0), 0) + crossing).toBeCloseTo(
      system.total_usd ?? 0,
      0,
    );
    expect(system.deployments.filter((d) => d.role === "copy").map((d) => d.name)).toEqual([
      "staging",
    ]);
  });

  it("offers a list to pick the owner from when many deployments declare one thing", async () => {
    const system = await history.deployments("prj_7f3a");
    const names = Array.from({ length: 40 }, (_, i) => `team-${String(i)}-with-a-long-name`);
    vi.spyOn(history, "deployments").mockResolvedValue({
      ...system,
      overlaps: [
        {
          address: "base:aws_s3_bucket.media",
          label: "media in base",
          reason: "all are the bucket media",
          choices: names.map((deployment) => ({ deployment, address: "aws_s3_bucket.media" })),
          owner: names[0] ?? "",
          usd: 3,
          decided: false,
        },
      ],
    });
    const save = vi.spyOn(history, "saveDeployments").mockResolvedValue(system);
    renderWithClient(<DeploymentsScreen {...at} />);
    const list = await screen.findByRole("combobox", { name: "Who owns media in base" });
    expect(within(list).getAllByRole("option")).toHaveLength(41);
    await userEvent.selectOptions(list, `${names[7] ?? ""} owns it`);
    expect(save.mock.lastCall?.[1]).toMatchObject({
      owners: { "base:aws_s3_bucket.media": names[7] },
    });
  });

  it("explains itself before the first scan", async () => {
    renderWithClient(<DeploymentsScreen org="atlas-team" slug="storefront" />);
    expect(await screen.findByRole("heading", { name: "Deployments" })).toBeVisible();
  });
});

describe("request flow", () => {
  it("asks again with the slider's number and can go back", async () => {
    const flow = vi.spyOn(history, "flow");
    renderWithClient(<FlowScreen {...at} />);
    const often = await screen.findByLabelText("How often it happens, a second at the peak");
    fireEvent.change(often, { target: { value: "3" } });
    await waitFor(() => {
      expect(flow.mock.lastCall?.[2]).toMatchObject({ scale: 3 });
    });
    await userEvent.click(await screen.findByRole("button", { name: "Reset the numbers" }));
    expect(screen.queryByRole("button", { name: "Reset the numbers" })).toBeNull();
  });

  it("says what is missing when nothing describes the load", async () => {
    vi.spyOn(history, "flow").mockRejectedValue(refused(404, "No load definition."));
    renderWithClient(<FlowScreen {...at} />);
    expect(await screen.findByText("No action to follow yet")).toBeVisible();
    expect(screen.getByRole("link", { name: "Describe your load" })).toBeVisible();
  });
});

describe("letting a terminal in", () => {
  it("shows who asks before it can be allowed", async () => {
    const answer = vi.spyOn(history, "answerDevice");
    renderWithClient(<ActivateScreen />);
    await userEvent.type(screen.getByLabelText("Code"), MOCK_DEVICE_CODE.replace("-", ""));
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("stackweight on build-server")).toBeVisible();
    expect(screen.getByText("203.0.113.24")).toBeVisible();
    expect(answer).not.toHaveBeenCalled();
    const box = screen.getByRole("checkbox", { name: /Also let it change projects/ });
    expect(box).not.toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(await screen.findByText("Your terminal is signed in")).toBeVisible();
    expect(answer.mock.lastCall?.[0]).toEqual({ code: MOCK_DEVICE_CODE, approve: true });
  });

  it("lets a terminal change projects only when the box is ticked, and offers it by role", async () => {
    const answer = vi.spyOn(history, "answerDevice");
    const shown = renderWithClient(<ActivateScreen />);
    const open = async () => {
      await userEvent.type(screen.getByLabelText("Code"), MOCK_DEVICE_CODE);
      await userEvent.click(screen.getByRole("button", { name: "Continue" }));
      await screen.findByText("stackweight on build-server");
    };
    await open();
    await userEvent.click(screen.getByRole("checkbox", { name: /Also let it change projects/ }));
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    await screen.findByText("Your terminal is signed in");
    expect(answer.mock.lastCall?.[0]).toMatchObject({ approve: true, changes: true });
    shown.unmount();
    const asked = await history.device(MOCK_DEVICE_CODE);
    vi.spyOn(history, "device").mockResolvedValue({ ...asked, may_change: false });
    renderWithClient(<ActivateScreen />);
    await open();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.getByText(/Your role doesn't allow that/)).toBeVisible();
  });

  it("never fills the code in from the address, so a link can't sign somebody in", async () => {
    search = `code=${MOCK_DEVICE_CODE}&user_code=${MOCK_DEVICE_CODE}`;
    renderWithClient(<ActivateScreen />);
    await act(async () => Promise.resolve());
    expect(screen.getByLabelText("Code")).toHaveValue("");
  });

  it("says when no terminal waits for a code", async () => {
    renderWithClient(<ActivateScreen />);
    await userEvent.type(screen.getByLabelText("Code"), "BCDF2345");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText(/No terminal is waiting for this code/)).toBeVisible();
  });
});
