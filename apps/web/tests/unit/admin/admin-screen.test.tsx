import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AdminScreen } from "@/components/admin/AdminScreen";
import { matchesUser } from "@/components/admin/UsersPanel";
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
          last_seen_at: null,
        },
        "A@B",
      ),
    ).toBe(true);
  });
});
