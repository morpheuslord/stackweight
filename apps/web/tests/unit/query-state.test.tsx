import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QueryState } from "@/components/ui/QueryState";
import { ApiNotWiredError } from "@/lib/api/errors";

const base = { isPending: false, isError: false, error: null, isFetching: false };

describe("query states", () => {
  it("loading shows a skeleton announced as loading", () => {
    render(
      <QueryState query={{ ...base, isPending: true }} what="projects">
        <p>done</p>
      </QueryState>,
    );
    expect(screen.getByRole("status", { name: "Loading projects" })).toBeInTheDocument();
    expect(screen.queryByText("done")).not.toBeInTheDocument();
  });

  it("an error offers to try again", async () => {
    const refetch = vi.fn();
    render(
      <QueryState
        query={{ ...base, isError: true, error: new Error("Server said no"), refetch }}
        what="projects"
      >
        <p>done</p>
      </QueryState>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load projects.");
    expect(screen.getByRole("alert")).toHaveTextContent("Server said no");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("a screen the server does not serve says so, with no retry", () => {
    render(
      <QueryState
        query={{
          ...base,
          isError: true,
          error: new ApiNotWiredError("benchmarks"),
          refetch: vi.fn(),
        }}
        what="benchmarks"
      >
        <p>done</p>
      </QueryState>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/does not serve benchmarks yet/);
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("empty shows the message instead of the content", () => {
    render(
      <QueryState query={base} what="teams" empty="No teams yet.">
        <p>done</p>
      </QueryState>,
    );
    expect(screen.getByText("No teams yet.")).toBeInTheDocument();
    expect(screen.queryByText("done")).not.toBeInTheDocument();
  });
});
