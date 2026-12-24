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
