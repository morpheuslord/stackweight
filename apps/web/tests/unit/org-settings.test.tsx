import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { visibleSections, OrgSettingsScreen } from "@/components/org/OrgSettingsScreen";
import { settingsChanges } from "@/components/org/GeneralPanel";
import { api } from "@/lib/api/source";
import { mockOrgs } from "@/lib/mocks/org";
import { renderWithClient } from "../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/atlas-team/settings",
}));

describe("visibleSections", () => {
  it("shows members and teams to every member, the rest by permission", () => {
    expect(visibleSections(["org.read"])).toEqual(["members", "teams"]);
    expect(
      visibleSections(["org.read", "org.members.manage", "org.audit.read", "org.settings.update"]),
    ).toEqual(["members", "invites", "teams", "audit", "general"]);
  });
});

describe("settingsChanges", () => {
  it("sends only the settings that changed", () => {
    const saved = mockOrgs[0]?.settings;
    if (!saved) throw new Error("fixture");
    expect(settingsChanges(saved, { ...saved })).toBeNull();
    expect(settingsChanges(saved, { ...saved, require_mfa: true })).toEqual({ require_mfa: true });
  });
});

describe("OrgSettingsScreen", () => {
  it("lists members with their roles", async () => {
    renderWithClient(<OrgSettingsScreen slug="atlas-team" />);
    const table = await screen.findByRole("table", { name: "Members of the organisation" });
    expect(within(table).getByRole("rowheader", { name: /Priya N/ })).toBeInTheDocument();
    expect(within(table).getByLabelText("Role for Asha R")).toHaveValue("member");
  });

  it("invite link copy shows expiry date", async () => {
    renderWithClient(<OrgSettingsScreen slug="atlas-team" />);
    await userEvent.click(await screen.findByRole("tab", { name: "Invitations" }));
    await userEvent.type(screen.getByLabelText("Email"), "new@atlas.example");
    await userEvent.click(screen.getByRole("button", { name: "Send invitation" }));
    const link = await screen.findByTestId("invite-link");
    expect(link).toHaveTextContent("/invite/");
    const notice = link.closest<HTMLElement>("[role=status]");
    if (!notice) throw new Error("no notice");
    expect(within(notice).getByRole("button", { name: "Copy link" })).toBeInTheDocument();
    expect(notice).toHaveTextContent(/Expires \d{1,2} [A-Z][a-z]{2} \d{4}/);
  });

  it("audit log filters by actor and action", async () => {
    const spy = vi.spyOn(api, "orgAudit");
    renderWithClient(<OrgSettingsScreen slug="atlas-team" />);
    await userEvent.click(await screen.findByRole("tab", { name: "Audit log" }));
    await screen.findByRole("table", { name: "Audit events, newest first" });
    await userEvent.selectOptions(screen.getByLabelText("Action"), "invite.created");
    await userEvent.selectOptions(screen.getByLabelText("Who"), "usr_cj");
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith("org_atlas", {
        limit: 50,
        actor_id: "usr_cj",
        action: "invite.created",
      });
    });
    spy.mockRestore();
  });

  it("a member without manage rights sees no member controls", async () => {
    const base = mockOrgs[0];
    if (!base) throw new Error("fixture");
    const spy = vi
      .spyOn(api, "org")
      .mockResolvedValue({ ...structuredClone(base), my_permissions: ["org.read"] });
    renderWithClient(<OrgSettingsScreen slug="atlas-team" />);
    await screen.findByRole("table", { name: "Members of the organisation" });
    expect(screen.queryByRole("button", { name: "Add member" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Invitations" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Role for Asha R")).not.toBeInTheDocument();
    spy.mockRestore();
  });

  it("only owners can hand out the owner role", async () => {
    const base = mockOrgs[0];
    if (!base) throw new Error("fixture");
    const spy = vi.spyOn(api, "org").mockResolvedValue({
      ...structuredClone(base),
      my_permissions: base.my_permissions.filter((p) => p !== "org.owners.manage"),
    });
    renderWithClient(<OrgSettingsScreen slug="atlas-team" />);
    const role = await screen.findByLabelText("Role for Asha R");
    expect(within(role).queryByRole("option", { name: "Owner" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Role for CJ")).not.toBeInTheDocument();
    spy.mockRestore();
  });
});
