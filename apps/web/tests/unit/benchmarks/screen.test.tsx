import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { BenchmarksScreen } from "@/components/benchmarks/BenchmarksScreen";
import { renderWithClient } from "../../render";

const PGBENCH = `transaction type: <builtin: select only>
number of clients: 8
tps = 9120.5 (without initial connection time)
`;

describe("benchmarks screen", () => {
  it("lists library entries with their sources", async () => {
    renderWithClient(<BenchmarksScreen org="atlas-team" slug="dating-app" />);
    const table = await screen.findByRole("table", { name: "Library benchmark entries" });
    expect(
      within(table).getAllByRole("link", { name: /DynamoDB burst and adaptive capacity/ }).length,
    ).toBeGreaterThan(0);
    await userEvent.selectOptions(screen.getByLabelText("Filter by provider"), "gcp");
    for (const code of within(table).getAllByText(/^(aws|azurerm|google)_/)) {
      expect(code.textContent).toMatch(/^google_/);
    }
  });

  it("benchmark import shows parsed entries before saving", async () => {
    renderWithClient(<BenchmarksScreen org="atlas-team" slug="dating-app" />);
    await screen.findByRole("table", { name: "Library benchmark entries" });
    await userEvent.type(screen.getByLabelText("Resource type"), "aws_db_instance");
    await userEvent.click(screen.getByLabelText("pgbench output"));
    await userEvent.paste(PGBENCH);
    await userEvent.click(screen.getByRole("button", { name: "Read output" }));

    const preview = await screen.findByRole("region", { name: /1 entry read, not saved yet/ });
    expect(within(preview).getByText("db_read_per_s")).toBeInTheDocument();
    expect(within(preview).getByText("9,120.5 ops/s")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: /This project/ }));
    expect(screen.queryByText("9,120.5 ops/s", { selector: "table *" })).not.toBeInTheDocument();

    await userEvent.click(within(preview).getByRole("button", { name: "Save 1 entry" }));
    expect(await screen.findByText(/Saved 1 entry/)).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "This project's benchmark entries" });
    await waitFor(() => {
      expect(within(table).getByText("9,120.5 ops/s")).toBeInTheDocument();
    });
  });

  it("shows why an import could not be read", async () => {
    renderWithClient(<BenchmarksScreen org="atlas-team" slug="dating-app" />);
    await screen.findByRole("table", { name: "Library benchmark entries" });
    await userEvent.type(screen.getByLabelText("Resource type"), "aws_db_instance");
    await userEvent.click(screen.getByLabelText("pgbench output"));
    await userEvent.paste("not a pgbench run");
    await userEvent.click(screen.getByRole("button", { name: "Read output" }));
    expect(await screen.findByText(/No 'transaction type' line/)).toBeInTheDocument();
  });

  it("viewer sees no import controls", async () => {
    renderWithClient(<BenchmarksScreen org="atlas-team" slug="analytics-gcp" />);
    expect(await screen.findByText(/Importing results needs editor access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Read output" })).not.toBeInTheDocument();
  });
});
