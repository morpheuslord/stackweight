import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AdminScreen } from "@/components/admin/AdminScreen";
import { isLastActiveSuperadmin, matchesUser } from "@/components/admin/UsersPanel";
import { renderWithClient } from "../../render";

describe("instance administration", () => {
  it("superadmin sees instance admin with pricing status per provider", async () => {
    renderWithClient(<AdminScreen />);
    expect(
      await screen.findByRole("heading", { name: "Instance administration" }),
    ).toBeInTheDocument();
    const aws = await screen.findByRole("article", { name: "AWS prices" });
    expect(within(aws).getByText("412,806")).toBeInTheDocument();
    const gcp = screen.getByRole("article", { name: "Google Cloud prices" });
    expect(within(gcp).getByText("Failed")).toBeInTheDocument();
    expect(within(gcp).getByText(/active snapshot stays in use/)).toBeInTheDocument();
  });

  it("refresh queues jobs for the chosen providers", async () => {
    renderWithClient(<AdminScreen />);
    await screen.findByRole("article", { name: "AWS prices" });
    const form = screen.getByRole("form", { name: "Refresh prices" });
    await userEvent.click(within(form).getByRole("checkbox", { name: "AWS" }));
    await userEvent.click(within(form).getByRole("button", { name: "Refresh prices" }));
    expect(await within(form).findByText(/Queued 2 jobs/)).toBeInTheDocument();
  });

  it("lists users and filters them", async () => {
    renderWithClient(<AdminScreen />);
    await userEvent.click(await screen.findByRole("tab", { name: "Users" }));
    const table = await screen.findByRole("table", { name: "Users on this instance" });
    expect(within(table).getByText("Mira Patel")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search users"), "homelab");
    expect(within(table).queryByText("Mira Patel")).not.toBeInTheDocument();
    expect(
      matchesUser(
        {
          id: "u",
          email: "a@b.c",
          display_name: null,
          is_superadmin: false,
          totp_enabled: false,
          orgs: ["x"],
          disabled: false,
          disabled_at: null,
          created_at: "2026-12-01T00:00:00Z",
        },
        "A@B",
      ),
    ).toBe(true);
  });

  it("disables a user after confirming, and enables them again", async () => {
    renderWithClient(<AdminScreen />);
    await userEvent.click(await screen.findByRole("tab", { name: "Users" }));
    await screen.findByRole("table", { name: "Users on this instance" });
    await userEvent.click(screen.getByRole("button", { name: "Disable Mira Patel" }));
    await userEvent.click(screen.getByRole("button", { name: "Disable Mira Patel" }));
    expect(await screen.findByRole("button", { name: "Enable Mira Patel" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Enable Mira Patel" }));
    expect(await screen.findByRole("button", { name: "Disable Mira Patel" })).toBeInTheDocument();
  });

  it("the only superadmin cannot be demoted or disable themselves", async () => {
    renderWithClient(<AdminScreen />);
    await userEvent.click(await screen.findByRole("tab", { name: "Users" }));
    await screen.findByRole("table", { name: "Users on this instance" });
    expect(
      screen.getByRole("button", { name: "Remove instance administration from CJ" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Disable CJ" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Make Tomás Reyes a superadmin" }));
    expect(
      await screen.findByRole("button", {
        name: "Remove instance administration from Tomás Reyes",
      }),
    ).toBeEnabled();
  });

  it("lists organisations with member and project counts", async () => {
    renderWithClient(<AdminScreen />);
    await userEvent.click(await screen.findByRole("tab", { name: "Organisations" }));
    const table = await screen.findByRole("table", { name: "Organisations on this instance" });
    const row = within(table).getByText("Atlas team").closest("tr");
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText("4")).toBeInTheDocument();
  });

  it("counts enabled superadmins only", () => {
    const base = {
      email: "a@b.c",
      display_name: null,
      totp_enabled: false,
      orgs: [],
      disabled_at: null,
      created_at: "2026-12-01T00:00:00Z",
    };
    const a = { ...base, id: "a", is_superadmin: true, disabled: false };
    const b = { ...base, id: "b", is_superadmin: true, disabled: true };
    expect(isLastActiveSuperadmin(a, [a, b])).toBe(true);
    expect(isLastActiveSuperadmin(b, [a, b])).toBe(false);
  });
});
