import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ProjectSettingsScreen } from "@/components/settings/ProjectSettingsScreen";
import { percentError, toSettings } from "@/components/settings/ProjectSettingsForm";
import { createHttpSource } from "@/lib/api/http-source";
import { createApiClient } from "@/lib/api/client";
import { mockProjects } from "@/lib/mocks/projects";
import { renderWithClient } from "../render";

describe("project settings form", () => {
  it("maintainer changes retention, discounts and commitments", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="dating-app" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    expect(within(form).getByLabelText("AWS discount (%)")).toHaveValue("8");
    await userEvent.click(
      within(form).getByRole("switch", { name: "Keep uploaded archives after parsing" }),
    );
    await userEvent.type(within(form).getByLabelText("Azure discount (%)"), "12.5");
    await userEvent.click(within(form).getByRole("button", { name: "Add commitment" }));
    const second = within(form).getByRole("listitem", { name: "Commitment 2" });
    await userEvent.selectOptions(within(second).getByLabelText("Provider"), "gcp");
    await userEvent.selectOptions(within(second).getByLabelText("Term"), "3");
    await userEvent.type(within(second).getByLabelText("Coverage (%)"), "40");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const saved = mockProjects.find((p) => p.slug === "dating-app")?.settings;
      expect(saved?.retain_uploads).toBe(true);
      expect(saved?.discounts).toEqual({ aws: "8", azure: "12.5" });
      expect(saved?.commitments?.[1]).toEqual({
        provider: "gcp",
        kind: "savings_plan",
        coverage_percent: "40",
        term_years: 3,
      });
    });
  });

  it("refuses a percentage over 100 before calling the server", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="ops-tooling" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    await userEvent.type(within(form).getByLabelText("AWS discount (%)"), "140");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect(await within(form).findByText(/Fix the highlighted fields/)).toBeInTheDocument();
    expect(within(form).getByLabelText("AWS discount (%)")).toHaveAttribute("aria-invalid", "true");
    expect(mockProjects.find((p) => p.slug === "ops-tooling")?.settings.discounts).toEqual({});
  });

  it("editor sees the settings read only", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="payments-edge" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    expect(within(form).getByText(/Only maintainers can change these settings/)).toBeVisible();
    expect(within(form).getByLabelText("AWS discount (%)")).toBeDisabled();
    expect(
      within(form).getByRole("switch", { name: "Keep uploaded archives after parsing" }),
    ).toBeDisabled();
    expect(within(form).queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
    expect(within(form).queryByRole("button", { name: "Add commitment" })).not.toBeInTheDocument();
  });

  it("drops blank discounts and normalises numbers", () => {
    expect(percentError("", false)).toBeNull();
    expect(percentError("", true)).toMatch(/0 to 100/);
    expect(percentError("-1", false)).toMatch(/0 to 100/);
    expect(
      toSettings(true, { aws: " 05 ", azure: "", gcp: "" }, [
        { key: 0, provider: "azure", kind: "reserved", coverage: "50.0", term: 1 },
      ]),
    ).toEqual({
      retain_uploads: true,
      discounts: { aws: "5" },
      commitments: [{ provider: "azure", kind: "reserved", coverage_percent: "50", term_years: 1 }],
    });
  });

  it("saves through PATCH /projects/{id} with the settings body", async () => {
    const seen: Request[] = [];
    const project = {
      id: "p1",
      org_id: "o1",
      name: "Shop",
      slug: "shop",
      created_at: "2026-12-01T00:00:00Z",
      settings: { retain_uploads: true, discounts: {}, commitments: [] },
      my_permissions: ["project.read", "project.settings.update"],
    };
    const src = createHttpSource(
      createApiClient({
        baseUrl: "http://stackweight.test",
        cookies: () => "sw_csrf=t",
        fetch: (req: Request) => {
          seen.push(req.clone());
          return Promise.resolve(
            new Response(JSON.stringify(project), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        },
      }),
    );
    const saved = await src.updateProjectSettings("p1", { retain_uploads: true });
    expect(saved.settings.retain_uploads).toBe(true);
    const req = seen[0];
    expect(req?.method).toBe("PATCH");
    expect(new URL(req?.url ?? "").pathname).toBe("/api/v1/projects/p1");
    expect(await req?.json()).toEqual({ settings: { retain_uploads: true } });
  });
});
