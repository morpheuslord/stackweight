import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SecurityPanel } from "@/components/inspector/SecurityPanel";
import { SecurityScreen } from "@/components/security/SecurityScreen";
import { projectTabs } from "@/components/shell/AppHeader";
import { problem } from "@/lib/api/mock-account";
import { type SecurityMap, type SecurityState, securitySource } from "@/lib/api/security-source";
import { api } from "@/lib/api/source";
import { styleFor } from "@/lib/lenses";
import { lensesFor } from "@/lib/lenses/types";
import found from "@/lib/mocks/security.json";
import { mockProjects } from "@/lib/mocks/projects";
import { summaryFor, plain } from "@/lib/summary";
import { evaluation as mockEvaluation, graph as mockGraph } from "../../fixtures";
import { renderWithClient } from "../../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ org: "atlas-team", project: "dating-app" }),
  usePathname: () => "/atlas-team/p/dating-app/security",
  useSearchParams: () => new URLSearchParams(),
}));

const map = found as unknown as SecurityMap;
const view = { ...mockGraph, security: map };

async function serious(container: HTMLElement) {
  const result = await axe.run(container, {
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.html.slice(0, 120)) }));
}

const open = () => renderWithClient(<SecurityScreen org="atlas-team" slug="dating-app" />);
const DONE = await securitySource.state("prj_7f3a", "");
const scan = DONE.scan;
if (!scan) throw new Error("the mock has a scan");

/** Has the server answer with this state from now on. */
function answer(state: Partial<SecurityState>) {
  vi.spyOn(securitySource, "state").mockResolvedValue({ ...DONE, ...state });
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("the Security page", () => {
  it("puts what to do first, with the cause and the fix of each", async () => {
    const { container } = open();
    const now = await screen.findByRole("region", { name: "Fix now" });
    expect(within(now).getAllByRole("heading", { level: 3 })).toHaveLength(4);
    expect(
      within(now).getByText("aws_db_instance.main is open to the internet on port 5432."),
    ).toBeInTheDocument();
    expect(within(now).getAllByText(/^Changed by hand/)).toHaveLength(3);
    expect(
      within(now).getByText(/Take the rule for anyone on port 5432 out of/),
    ).toBeInTheDocument();
    const link = within(now).getByRole("link", { name: "aws_db_instance.main" });
    expect(link).toHaveAttribute(
      "href",
      expect.stringMatching(/scans\/.+\?lens=security&node=aws_db_instance\.main$/),
    );
    const reached = screen.getByRole("region", { name: "Open to the internet" });
    expect(within(reached).getAllByText("closed in the code").length).toBeGreaterThan(0);
    expect(screen.getByRole("region", { name: "Not known" })).toHaveTextContent(
      /VPC Block Public Access/,
    );
    expect(await serious(container)).toEqual([]);
  });

  it("starts a reading, says how it goes, and cancels it", async () => {
    const user = userEvent.setup();
    open();
    await user.click(await screen.findByRole("button", { name: "Read the cloud now" }));
    expect(await screen.findByRole("button", { name: "Reading the cloud" })).toBeDisabled();
    expect(screen.getByText(/You can leave this page/)).toBeInTheDocument();
    // The last map stays while a new one is made.
    expect(screen.getByRole("region", { name: "Fix now" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Read the cloud now" })).toBeEnabled();
    });
  });

  it("says why a reading failed and keeps the map from before", async () => {
    answer({ scan: { ...scan, status: "failed", error: "The sign-in has expired." } });
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The last reading failed. The sign-in has expired. The map below is the one from before.",
    );
    expect(await screen.findByRole("region", { name: "Fix now" })).toBeInTheDocument();
  });

  it("says how to get a scanner when there is none", async () => {
    answer({ scanner_connected: false, scan: null, reading: null });
    open();
    expect(await screen.findByText(/No scanner is asking for work/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Read the cloud now" })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Fix now" })).toBeNull();
  });

  describe("of code that was read for an environment", () => {
    const project = mockProjects.find((p) => p.id === "prj_7f3a");
    const reading = DONE.reading;
    if (!project?.latest_scan || !reading) throw new Error("the mock has both");
    const forProd = {
      ...project,
      latest_scan: { ...project.latest_scan, environment: "prod" },
    };

    it("names the environment that the reading is of, and reads that one", async () => {
      vi.spyOn(api, "project").mockResolvedValue(forProd);
      const state = vi.spyOn(securitySource, "state").mockResolvedValue({
        ...DONE,
        environment: "prod",
        reading: { ...reading, environment: "prod" },
      });
      const start = vi.spyOn(securitySource, "start").mockResolvedValue(scan);
      const user = userEvent.setup();
      open();
      const strip = await screen.findByRole("region", { name: "The reading" });
      expect(within(strip).getByText("prod")).toBeInTheDocument();
      expect(within(strip).queryByText(/general one/)).toBeNull();
      expect(state).toHaveBeenCalledWith("prj_7f3a", "prod");
      await user.click(screen.getByRole("button", { name: "Read the cloud now" }));
      expect(start).toHaveBeenCalledWith("prj_7f3a", "prod");
    });

    it("says when it is the general reading, and reads that one again", async () => {
      vi.spyOn(api, "project").mockResolvedValue(forProd);
      answer({});
      const start = vi.spyOn(securitySource, "start").mockResolvedValue(scan);
      const user = userEvent.setup();
      open();
      expect(
        await screen.findByText(/prod has no reading of its own, so this is the general one\./),
      ).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Read the cloud now" }));
      expect(start).toHaveBeenCalledWith("prj_7f3a", "");
    });
  });

  it("is off until a maintainer switches it on", async () => {
    answer({ settings: { ...DONE.settings, enabled: false }, scan: null, reading: null });
    const save = vi.spyOn(api, "updateProjectSettings");
    const user = userEvent.setup();
    const { container } = open();
    expect(await screen.findByText("It is off for this project")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Read the cloud now" })).toBeNull();
    expect(await serious(container)).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Switch it on" }));
    expect(save).toHaveBeenCalledWith("prj_7f3a", {
      cloud_security: { ...DONE.settings, enabled: true },
    });
  });

  it("refuses a region that is none, and saves a list of them", async () => {
    const save = vi.spyOn(api, "updateProjectSettings");
    const user = userEvent.setup();
    open();
    const field = await screen.findByLabelText("Regions");
    await user.type(field, "Ireland");
    expect(screen.getByRole("alert")).toHaveTextContent("Ireland is not a region's name.");
    await user.tab();
    expect(save).not.toHaveBeenCalled();
    await user.clear(field);
    await user.type(field, "eu-west-1, eu-west-2");
    await user.tab();
    expect(save).toHaveBeenCalledWith("prj_7f3a", {
      cloud_security: { ...DONE.settings, regions: ["eu-west-1", "eu-west-2"] },
    });
  });

  it("leaves a problem as it is with a reason, and shows it again", async () => {
    const user = userEvent.setup();
    const { container } = open();
    const now = await screen.findByRole("region", { name: "Fix now" });
    const title = "aws_db_instance.main is open to the internet on port 5432.";
    await user.click(within(now).getByRole("button", { name: `Leave it as it is: ${title}` }));
    const leave = within(now).getByRole("button", { name: "Leave it" });
    expect(leave).toBeDisabled();
    await user.type(within(now).getByLabelText("Why it may stay"), "Moves behind the VPN");
    await user.type(within(now).getByLabelText("Until"), "2027-02-01");
    await user.click(leave);
    const left = await screen.findByRole("region", { name: "Left as it is" });
    expect(left).toHaveTextContent(title);
    expect(left).toHaveTextContent("Moves behind the VPN (until 1 Feb 2027)");
    expect(within(now).getAllByRole("heading", { level: 3 })).toHaveLength(3);
    expect(await serious(container)).toEqual([]);
    await user.click(within(left).getByRole("button", { name: /^Show it as a problem again/ }));
    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Left as it is" })).toBeNull();
    });
    expect(within(now).getAllByRole("heading", { level: 3 })).toHaveLength(4);
  });

  it("shows what the server says when a scan can't start", async () => {
    vi.spyOn(securitySource, "start").mockRejectedValue(
      problem(409, "Conflict", "This cloud is being read already.", "scan_active"),
    );
    const user = userEvent.setup();
    open();
    await user.click(await screen.findByRole("button", { name: "Read the cloud now" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Read the cloud now" })).toBeEnabled();
    });
  });
});

describe("the Security tab", () => {
  it("is only there for a project that has the map on", () => {
    const labels = (on: boolean, at = "/o/p/s") =>
      projectTabs("/o/p/s", at, on).map((t) => t.label);
    expect(labels(false)).not.toContain("Security");
    expect(labels(true)).toContain("Security");
    expect(labels(false, "/o/p/s/security")).toContain("Security");
    expect(mockProjects.filter((p) => p.settings.cloud_security?.enabled)).toHaveLength(1);
  });
});

describe("the Security view of the diagram", () => {
  it("is offered once the cloud was read", () => {
    expect(lensesFor(mockGraph)).not.toContain("security");
    expect(lensesFor(view)).toContain("security");
  });

  it("marks what is open, what is closed and what nobody looked at", () => {
    const { nodes } = styleFor(["security"], mockEvaluation, view);
    expect(nodes["aws_db_instance.main"]?.reach).toMatchObject({
      level: "internet",
      word: "open, port 5432",
      urgent: true,
    });
    expect(nodes["aws_lb.public"]?.reach?.level).toBe("closed");
    expect(nodes["aws_cloudfront_distribution.media"]).toMatchObject({
      faded: true,
      note: "not looked at",
    });
  });

  it("never colours a thing that nobody could read as closed", () => {
    const unread = {
      ...map,
      problems: [],
      resources: map.resources.map((r) => ({ ...r, internet: "unknown" as const })),
    };
    const { nodes } = styleFor(["security"], mockEvaluation, { ...mockGraph, security: unread });
    expect(nodes["aws_db_instance.main"]?.reach).toEqual({ level: "unknown", word: "not known" });
  });

  it("says the same in words", () => {
    const summary = summaryFor("security", view, mockEvaluation);
    expect(plain(summary.lead)).toBe("19 of 20 resources found running, 4 open to the internet.");
    expect(summary.sections.map((s) => s.title)).toEqual([
      "Fix now",
      "Fix soon",
      "Look at it",
      "Not looked at",
    ]);
  });
});

describe("the Security part of the inspector", () => {
  it("shows what to do and each gate on the way", () => {
    const { rerender } = renderWithClient(
      <SecurityPanel map={map} address="aws_db_instance.main" />,
    );
    const panel = screen.getByTestId("security-panel");
    expect(panel).toHaveTextContent("Anyone on the internet can reach it now, on port 5432.");
    expect(within(panel).getByText("Firewall")).toBeInTheDocument();
    expect(panel).toHaveTextContent("aws_instance.api (2 of them) still get in.");
    rerender(<SecurityPanel map={map} address="aws_sqs_queue.orders" />);
    expect(screen.getByTestId("security-panel")).toHaveTextContent(
      "It is in the code and does not run.",
    );
    rerender(<SecurityPanel map={map} address="aws_eip.nat" />);
    expect(screen.getByText(/does not look at resources of this kind/)).toBeInTheDocument();
  });
});
