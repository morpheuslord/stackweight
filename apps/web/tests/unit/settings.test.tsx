import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AccessScreen } from "@/components/settings/AccessScreen";
import { renderWithClient } from "../render";

describe("project access settings", () => {
  it("editor cannot open project access settings", async () => {
    renderWithClient(<AccessScreen org="atlas-team" slug="payments-edge" />);
    expect(await screen.findByText(/You need maintainer access/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add access" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create key" })).not.toBeInTheDocument();
  });

  it("maintainer manages grants and keys", async () => {
    renderWithClient(<AccessScreen org="atlas-team" slug="dating-app" />);
    const table = await screen.findByRole("table", { name: "Who can use this project" });
    expect(within(table).getByText("(implicit)")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Person or team"), "u_dev");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "editor");
    await userEvent.click(screen.getByRole("button", { name: "Add access" }));
    await waitFor(() => {
      expect(within(table).getByText("Dev K")).toBeInTheDocument();
    });

    await userEvent.click(screen.getByRole("button", { name: "New key" }));
    await userEvent.type(await screen.findByLabelText("New key name"), "laptop-asha");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText(/Key .laptop-asha. created/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Done" }));

    const keys = screen.getByRole("table", { name: "Agent keys" });
    const ci = within(keys).getByText("ci-runner").closest("tr") as HTMLElement;
    await userEvent.click(within(ci).getByRole("button", { name: "Revoke" }));
    await userEvent.click(within(ci).getByRole("button", { name: "Revoke ci-runner" }));
    await waitFor(() => {
      expect(within(ci).getByText(/Revoked/)).toBeInTheDocument();
    });
  });
});
