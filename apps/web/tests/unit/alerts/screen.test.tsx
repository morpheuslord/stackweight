import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { describe, expect, it, vi } from "vitest";
import { AgentScreen } from "@/components/agent/AgentScreen";
import { AlertsScreen } from "@/components/alerts/AlertsScreen";
import { alertsSource } from "@/lib/api/alerts-source";
import { renderWithClient } from "../../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ org: "atlas-team", project: "dating-app" }),
  usePathname: () => "/atlas-team/p/dating-app/alerts",
  useSearchParams: () => new URLSearchParams(),
}));

async function serious(container: HTMLElement) {
  const result = await axe.run(container, {
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.html.slice(0, 120)) }));
}

const open = async () => {
  const user = userEvent.setup();
  const view = renderWithClient(<AlertsScreen org="atlas-team" slug="dating-app" />);
  await screen.findByRole("heading", { name: "What to watch" });
  await screen.findByText(/A third API server/);
  return { user, ...view };
};
const section = (name: string) => screen.getByRole("region", { name });

describe("the Alerts page", () => {
  it("shows what is watched, what is open and how each message went", async () => {
    const { container } = await open();
    const rules = section("What to watch");
    expect(within(rules).getByText("Over $1,400 a month")).toBeInTheDocument();
    expect(within(rules).getByText(/^since /)).toBeInTheDocument();
    expect(within(rules).getAllByText("all well")).toHaveLength(2);
    const history = section("History");
    expect(within(history).getByText("2 of 3 messages sent")).toBeInTheDocument();
    expect(within(history).getByText(/breaks first again, as before/)).toBeInTheDocument();
    expect(await serious(container)).toEqual([]);
  });

  it("adds a budget, after saying what is wrong with the amount", async () => {
    const { user } = await open();
    await user.click(screen.getByRole("button", { name: "New alert" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: /Over a budget/ }));
    await user.click(within(dialog).getByRole("button", { name: "Turn it on" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Enter a number above 0");
    expect(await serious(dialog)).toEqual([]);
    await user.type(within(dialog).getByLabelText("Dollars a month"), "$2,500");
    await user.click(within(dialog).getByRole("button", { name: "Turn it on" }));
    const rules = await screen.findByRole("region", { name: "What to watch" });
    expect(await within(rules).findByText("Over $2,500 a month")).toBeInTheDocument();
  });

  it("shows the signing key of a webhook once", async () => {
    const { user } = await open();
    await user.click(screen.getByRole("button", { name: "Add a place" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: /Webhook/ }));
    await user.type(within(dialog).getByLabelText("Address"), "https://alerts.example.com/hook");
    await user.type(within(dialog).getByLabelText("Name"), "Pager");
    await user.click(within(dialog).getByRole("button", { name: "Add" }));
    const key = await screen.findByTestId("signing-key");
    expect(key).toHaveTextContent(/^whsec_/);
    expect(await serious(await screen.findByRole("dialog"))).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Done" }));
    const places = await screen.findByRole("region", { name: "Where they go" });
    expect(await within(places).findByText("Webhook, alerts.example.com")).toBeInTheDocument();
    expect(screen.queryByTestId("signing-key")).toBeNull();
  });

  it("says why a test did not arrive", async () => {
    const { user } = await open();
    const test = vi.spyOn(alertsSource, "test").mockResolvedValueOnce([
      {
        id: "d",
        channel: "#platform",
        receiver: "hooks.slack.com",
        moment: "test",
        status: "failed",
        attempts: 1,
        created_at: "2026-12-25T10:00:00Z",
        sent_at: null,
        next_try_at: null,
        error: "It answered 404.",
      },
    ]);
    const [button] = within(section("Where they go")).getAllByRole("button", {
      name: "Send a test",
    });
    await user.click(button as HTMLElement);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Not sent to hooks.slack.com. It answered 404.",
    );
    test.mockRestore();
    await user.click(button as HTMLElement);
    expect(await screen.findByText(/The test was sent/)).toBeInTheDocument();
  });

  it("turns an alert off and removes one", async () => {
    const { user } = await open();
    const rules = section("What to watch");
    const toggle = within(rules).getByRole("switch", { name: /Too few users/ });
    await user.click(toggle);
    expect(await within(rules).findByText("off")).toBeInTheDocument();
    await user.click(within(rules).getByRole("button", { name: "Change Too few users" }));
    await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
    await vi.waitFor(() => {
      expect(within(section("What to watch")).queryByText("Too few users")).toBeNull();
    });
  });

  it("gives a reader no buttons and no places", async () => {
    const read = vi.spyOn(alertsSource, "alerts").mockResolvedValue({
      rules: [],
      channels: null,
      can_change: false,
      mail: true,
    });
    renderWithClient(<AlertsScreen org="atlas-team" slug="dating-app" />);
    expect(await screen.findByText(/A maintainer of the project can set alerts up/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "New alert" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Where they go" })).toBeNull();
    read.mockRestore();
  });
});

describe("pull requests on the agent page", () => {
  it("has a file for GitHub and one for GitLab", async () => {
    const user = userEvent.setup();
    const { container } = renderWithClient(<AgentScreen org="atlas-team" slug="dating-app" />);
    const place = await screen.findByRole("region", { name: "Comment on pull requests" });
    expect(place).toHaveTextContent("pull-requests: write");
    await user.click(within(place).getByRole("tab", { name: "GitLab" }));
    expect(place).toHaveTextContent("STACKWEIGHT_COMMENT_TOKEN");
    expect(place).toHaveTextContent("STACKWEIGHT_REQUIRE_TAGS");
    expect(await serious(container)).toEqual([]);
  });
});
