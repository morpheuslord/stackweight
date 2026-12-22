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

  it("creates a key that may also read results, and lists what each key may do", async () => {
    renderWithClient(<AccessScreen org="atlas-team" slug="dating-app" />);
    const keys = await screen.findByRole("table", { name: "Agent keys" });
    expect(
      await within(keys).findByRole("list", { name: "ci-runner sends scans and reads results" }),
    ).toBeInTheDocument();
    expect(within(keys).getByRole("list", { name: "homelab-old sends scans" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "New key" }));
    const dialog = await screen.findByRole("dialog", { name: "Create an agent key" });
    expect(within(dialog).getByRole("checkbox", { name: /Send scans/ })).toBeChecked();
    const read = within(dialog).getByRole("checkbox", { name: /Read results/ });
    expect(read).not.toBeChecked();
    await userEvent.type(within(dialog).getByLabelText("New key name"), "ci-gate");
    await userEvent.click(read);
    await userEvent.click(within(dialog).getByRole("button", { name: "Create key" }));
    await userEvent.click(await within(dialog).findByRole("button", { name: "Done" }));
    expect(
      await within(keys).findByRole("list", { name: "ci-gate sends scans and reads results" }),
    ).toBeInTheDocument();
  });

  it("needs at least one thing the key may do", async () => {
    renderWithClient(<AccessScreen org="atlas-team" slug="dating-app" />);
    await userEvent.click(await screen.findByRole("button", { name: "New key" }));
    const dialog = await screen.findByRole("dialog", { name: "Create an agent key" });
    await userEvent.type(within(dialog).getByLabelText("New key name"), "nothing");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: /Send scans/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create key" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Choose at least one thing the key may do.",
    );
  });
});
