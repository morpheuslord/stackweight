import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { RequestsView } from "@/components/diagram/RequestsView";
import { AccessPanel } from "@/components/inspector/AccessPanel";
import { shopEvaluation, shopGraph } from "@/lib/mocks/shop";
import { evaluation as mockEvaluation, graph } from "../fixtures";

describe("requests view", () => {
  it("lists the requests and draws the chosen one step by step", async () => {
    const [view, evaluation] = await Promise.all([shopGraph(), shopEvaluation("scn_shop")]);
    const onSelect = vi.fn();
    render(<RequestsView view={view} evaluation={evaluation} onSelect={onSelect} />);
    const list = screen.getByRole("navigation", { name: "Requests" });
    const buttons = within(list).getAllByRole("button");
    expect(buttons).toHaveLength(evaluation.load.requests.length);
    await userEvent.click(within(list).getByRole("button", { name: /Open page/ }));
    const drawing = screen.getByRole("article", { name: "Open page request" });
    expect(within(drawing).getByText(/85 ms from arrival to reply/)).toBeInTheDocument();
    expect(within(drawing).getByText("Reply to the client")).toBeInTheDocument();
    expect(within(drawing).getAllByText("120 KB").length).toBeGreaterThan(0);
  });

  it("opens a step's resource in the inspector", async () => {
    const onSelect = vi.fn();
    render(<RequestsView view={graph} evaluation={mockEvaluation} onSelect={onSelect} />);
    const drawing = screen.getByRole("article", { name: "Send message request" });
    await userEvent.click(within(drawing).getByRole("button", { name: "db primary" }));
    expect(onSelect).toHaveBeenCalledWith("aws_db_instance.main");
  });

  it("names the rule and the share of every group that handles a request", async () => {
    const send = mockEvaluation.load.requests.find((r) => r.action === "send_message");
    const way = send?.routes?.[0];
    if (!send || !way) throw new Error("no send_message request with a route");
    const first = { ...way, at: ["aws_instance.api[0]"], share: 0.9 };
    const routes = [
      first,
      { ...first, at: ["aws_instance.api[1]"], share: 0.1 },
      { ...first, at: ["aws_instance.api[2]"], share: 0.5, is_copy: true },
      { ...first, at: [], share: 0, missing: "aws_lb_target_group.next" },
    ];
    const requests = [{ ...send, routes }];
    const evaluation = { ...mockEvaluation, load: { ...mockEvaluation.load, requests } };
    const onSelect = vi.fn();
    render(<RequestsView view={graph} evaluation={evaluation} onSelect={onSelect} />);
    const table = screen.getByRole("table", { name: "Where the rules in the code send it" });
    expect(within(table).getByText("90%")).toBeInTheDocument();
    expect(within(table).getByText("10%")).toBeInTheDocument();
    expect(within(table).getByText("a copy, nobody waits for it")).toBeInTheDocument();
    expect(within(table).getByText(/nothing is registered with/)).toBeInTheDocument();
    expect(within(table).getAllByText("aws_lb_listener.https, default action")).toHaveLength(4);
    const handled = within(table).getAllByRole("button");
    await userEvent.click(handled[0] as HTMLElement);
    expect(onSelect).toHaveBeenCalledWith("aws_instance.api[0]");
  });

  it("says how to spell a request out when none is", () => {
    const bare = { ...mockEvaluation, load: { ...mockEvaluation.load, requests: [] } };
    render(<RequestsView view={graph} evaluation={bare} onSelect={vi.fn()} />);
    expect(screen.getByText("No request is spelled out yet")).toBeInTheDocument();
  });
});

describe("access panel", () => {
  it("says who can reach a database, and from which rule", () => {
    render(<AccessPanel view={graph} evaluation={mockEvaluation} address="aws_db_instance.main" />);
    expect(screen.getAllByText(/5432/).length).toBeGreaterThan(0);
  });

  it("lists what a server's role may do", () => {
    render(<AccessPanel view={graph} evaluation={mockEvaluation} address="aws_instance.api[0]" />);
    expect(screen.getAllByText(/s3:PutObject/).length).toBeGreaterThan(0);
  });
});
