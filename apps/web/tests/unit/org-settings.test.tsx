import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { PAGE, rangeStart } from "@/components/org/AuditPanel";
import { visibleSections, OrgScreen } from "@/components/org/OrgScreen";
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
    ).toEqual(["members", "teams", "invitations", "audit", "settings"]);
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

describe("OrgScreen", () => {
  it("lists members with their roles", async () => {
    renderWithClient(<OrgScreen slug="atlas-team" section="members" />);
    const table = await screen.findByRole("table", { name: "Members of the organisation" });
    expect(within(table).getByRole("rowheader", { name: /Priya N/ })).toBeInTheDocument();
    expect(within(table).getByLabelText("Role for Asha R")).toHaveValue("member");
  });

  it("invite link copy shows expiry date", async () => {
    renderWithClient(<OrgScreen slug="atlas-team" section="invitations" />);
    await userEvent.type(await screen.findByLabelText("Email"), "new@atlas.example");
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
    renderWithClient(<OrgScreen slug="atlas-team" section="audit" />);
    await screen.findByRole("table", { name: "Audit events, newest first" });
    await screen.findByRole("option", { name: "invite.created" });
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

  it("audit log filters by kind, target and time, and shows who acted", async () => {
    const spy = vi.spyOn(api, "orgAudit");
    renderWithClient(<OrgScreen slug="atlas-team" section="audit" />);
    const table = await screen.findByRole("table", { name: "Audit events, newest first" });
    expect(within(table).getAllByText("cj@atlas.example").length).toBeGreaterThan(0);
    await screen.findByRole("option", { name: "team" });
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "team.");
    await userEvent.selectOptions(screen.getByLabelText("Target"), "team");
    await userEvent.selectOptions(screen.getByLabelText("Since"), "90d");
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith("org_atlas", {
        limit: 50,
        action_prefix: "team.",
        target_type: "team",
        after: rangeStart("90d"),
      });
    });
    expect(await screen.findByText("team.member.added", { selector: "code" })).toBeInTheDocument();
    expect(screen.queryByText("invite.created", { selector: "code" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith("org_atlas", { limit: 50 });
    });
    spy.mockRestore();
  });

  it("audit log pages back by the last event", async () => {
    const page = Array.from({ length: PAGE }, (_, i) => ({
      id: `ev_${String(i)}`,
      at: new Date(Date.UTC(2026, 11, 1) - i * 60_000).toISOString(),
      actor_type: "user",
      actor_id: null,
      action: "project.updated",
      target_type: "project",
      target_id: null,
      data: {},
      ip: null,
      user_agent: null,
    }));
    const spy = vi.spyOn(api, "orgAudit").mockResolvedValue(page);
    renderWithClient(<OrgScreen slug="atlas-team" section="audit" />);
    await screen.findByRole("table", { name: "Audit events, newest first" });
    expect(screen.getByRole("button", { name: "Newer events" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Older events" }));
    const last = page.at(-1);
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith("org_atlas", {
        limit: 50,
        before: last?.at,
        before_id: last?.id,
      });
    });
    expect(screen.getByText(/Page 2/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Newer events" }));
    await waitFor(() => {
      expect(spy).toHaveBeenLastCalledWith("org_atlas", { limit: 50 });
    });
    spy.mockRestore();
  });

  it("resends an invitation and shows the new link, and marks expired ones", async () => {
    const spy = vi.spyOn(api, "resendInvite");
    renderWithClient(<OrgScreen slug="atlas-team" section="invitations" />);
    const table = await screen.findByRole("table");
    const expired = within(table).getByRole("row", { name: /sam@contractor\.example/ });
    expect(within(expired).getByText("expired")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Resend the invitation for sam@contractor.example" }),
    );
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith("org_atlas", "inv_2");
    });
    const link = await screen.findByTestId("invite-link");
    expect(link).toHaveTextContent("/invite/");
    spy.mockRestore();
  });

  it("creates a team, adds a member and deletes it", async () => {
    renderWithClient(<OrgScreen slug="atlas-team" section="teams" />);
    await screen.findByRole("list", { name: "Members of Platform team" });
    await userEvent.type(screen.getByLabelText("New team"), "Data team");
    await userEvent.click(screen.getByRole("button", { name: "Create team" }));
    const members = await screen.findByRole("list", { name: "Members of Data team" });
    expect(within(members).getByText("No members yet.")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Add to Data team"), "usr_asha");
    await userEvent.click(
      within(screen.getByLabelText("Add to Data team").closest("form") as HTMLElement).getByRole(
        "button",
        { name: "Add" },
      ),
    );
    expect(
      await screen.findByRole("button", { name: "Remove Asha R from Data team" }),
    ).toBeInTheDocument();
    const card = members.closest("li") as HTMLElement;
    await userEvent.click(within(card).getByRole("button", { name: "Delete" }));
    await userEvent.click(within(card).getByRole("button", { name: "Delete Data team" }));
    await waitFor(() => {
      expect(screen.queryByRole("list", { name: "Members of Data team" })).not.toBeInTheDocument();
    });
  });

  it("a member without manage rights sees no member controls", async () => {
    const base = mockOrgs[0];
    if (!base) throw new Error("fixture");
    const spy = vi
      .spyOn(api, "org")
      .mockResolvedValue({ ...structuredClone(base), my_permissions: ["org.read"] });
    renderWithClient(<OrgScreen slug="atlas-team" section="members" />);
    await screen.findByRole("table", { name: "Members of the organisation" });
    expect(screen.queryByRole("button", { name: "Add member" })).not.toBeInTheDocument();
    expect(visibleSections(["org.read"])).not.toContain("invitations");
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
    renderWithClient(<OrgScreen slug="atlas-team" section="members" />);
    const role = await screen.findByLabelText("Role for Asha R");
    expect(within(role).queryByRole("option", { name: "Owner" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Role for CJ")).not.toBeInTheDocument();
    spy.mockRestore();
  });
});
