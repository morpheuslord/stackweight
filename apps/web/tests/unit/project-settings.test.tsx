import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ProjectSettingsScreen } from "@/components/settings/ProjectSettingsScreen";
import { deleteSubject } from "@/components/settings/DeleteProject";
import {
  creditError,
  monthError,
  monthHoursError,
  percentError,
  usedError,
  regionError,
  toSettings,
  viewerShares,
} from "@/components/settings/ProjectSettingsForm";
import { createHttpSource } from "@/lib/api/http-source";
import { createApiClient } from "@/lib/api/client";
import { mockProjects } from "@/lib/mocks/projects";
import { renderWithClient } from "../render";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  useParams: () => ({}),
  usePathname: () => "/",
}));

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
    await userEvent.type(within(second).getByLabelText("Saving (%)"), "28");
    await userEvent.type(within(second).getByLabelText("Used (%)"), "80");
    await userEvent.type(within(form).getByLabelText("Google Cloud credit"), "300");
    const hours = within(form).getByLabelText("Hours in the month");
    await userEvent.clear(hours);
    await userEvent.type(hours, "744");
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
        payment: "no_upfront",
        discount_percent: "28",
        used_percent: "80",
      });
      expect(saved?.month_hours).toBe(744);
      expect(saved?.credits).toEqual({ gcp: "300" });
    });
  });

  it("keeps discounts and default regions of platforms besides the clouds", () => {
    const settings = toSettings(
      false,
      { vercel: " 10 ", aws: "" },
      [],
      { aws: "ap-south-1", azure: "", gcp: "" },
      undefined,
      true,
      { aws: "us-east-1", azure: "eastus", vercel: "bom1" },
    );
    expect(settings.discounts).toEqual({ vercel: "10" });
    expect(settings.default_regions).toEqual({ aws: "ap-south-1", vercel: "bom1" });
  });

  it("maintainer turns the free allowances off", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="dating-app" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    const toggle = within(form).getByRole("switch", { name: "Apply free allowances" });
    expect(toggle).toBeChecked();
    await userEvent.click(toggle);
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() =>
      expect(
        mockProjects.find((p) => p.slug === "dating-app")?.settings.apply_free_allowances,
      ).toBe(false),
    );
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
    expect(usedError("")).toBeNull();
    expect(usedError("0")).toMatch(/above 0/);
    expect(
      toSettings(true, { aws: " 05 ", azure: "", gcp: "" }, [
        {
          key: 0,
          provider: "azure",
          kind: "reserved",
          coverage: "50.0",
          term: 1,
          saving: "",
          used: "",
          payment: "all_upfront",
        },
      ]),
    ).toEqual({
      retain_uploads: true,
      apply_free_allowances: true,
      default_regions: {},
      discounts: { aws: "5" },
      commitments: [
        {
          provider: "azure",
          kind: "reserved",
          coverage_percent: "50",
          term_years: 1,
          payment: "all_upfront",
          discount_percent: null,
          used_percent: "100",
        },
      ],
    });
  });

  it("checks the hours of the month and the credits", () => {
    expect(monthHoursError("730")).toBeNull();
    expect(monthHoursError("745")).toMatch(/1 to 744/);
    expect(monthHoursError("")).toMatch(/whole hours/);
    expect(creditError(" ")).toBeNull();
    expect(creditError("-5")).toMatch(/0 or more/);
    const bill = { monthHours: 672, credits: { aws: " 100.50 ", azure: "0", gcp: "" } };
    const regions = { aws: "", azure: "", gcp: "" };
    expect(toSettings(false, {}, [], regions, undefined, true, {}, bill)).toMatchObject({
      month_hours: 672,
      credits: { aws: "100.5" },
    });
  });

  it("checks the month and turns viewer percentages into shares", () => {
    expect(monthError("1")).toBeNull();
    expect(monthError("0")).toMatch(/1 to 120/);
    expect(monthError("2.5")).toMatch(/whole month/);
    expect(viewerShares({})).toEqual({ viewers: null, error: null });
    expect(viewerShares({ india: "70", europe: " 30 " })).toEqual({
      viewers: { india: 0.7, europe: 0.3 },
      error: null,
    });
    expect(viewerShares({ india: "70" }).error).toMatch(/add up to 70%/);
    expect(viewerShares({ india: "-5" }).error).toMatch(/0 to 100/);
    expect(
      toSettings(false, { aws: "", azure: "", gcp: "" }, [], undefined, {
        month: 6,
        viewers: { india: 1 },
      }),
    ).toMatchObject({ estimate_month: 6, viewers: { india: 1 } });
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

  it("sends a rename as PATCH with the name and a delete as DELETE", async () => {
    const seen: Request[] = [];
    const project = {
      id: "p1",
      org_id: "o1",
      name: "Shop two",
      slug: "shop",
      created_at: "2026-12-01T00:00:00Z",
      settings: { retain_uploads: false, display_currency: "USD" },
      my_permissions: ["project.read", "project.settings.update"],
      created_by: "u1",
      mine: true,
    };
    const src = createHttpSource(
      createApiClient({
        baseUrl: "http://stackweight.test",
        cookies: () => "sw_csrf=t",
        fetch: (req: Request) => {
          seen.push(req.clone());
          const body = req.method === "DELETE" ? null : JSON.stringify(project);
          return Promise.resolve(
            new Response(body, {
              status: req.method === "DELETE" ? 204 : 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        },
      }),
    );
    const renamed = await src.renameProject("p1", "Shop two");
    expect(renamed.name).toBe("Shop two");
    expect(renamed.mine).toBe(true);
    expect(await seen[0]?.json()).toEqual({ name: "Shop two" });
    await src.deleteProject("p1");
    expect(seen[1]?.method).toBe("DELETE");
    expect(new URL(seen[1]?.url ?? "").pathname).toBe("/api/v1/projects/p1");
  });
});

describe("project card", () => {
  it("shows the default regions and only US dollars", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="dating-app" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    expect(within(form).getByLabelText("AWS region")).toHaveValue("ap-south-1");
    expect(within(form).getByLabelText("Google Cloud region")).toHaveValue("");
    const currency = within(form).getByLabelText("Display currency");
    expect(currency).toBeDisabled();
    expect(
      within(currency)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["USD, US dollar"]);
    expect(within(form).getByText("USD only for now.")).toBeInTheDocument();
    expect(within(form).getByLabelText("Slug")).toHaveAttribute("readonly");
  });

  it("saves a default region and a new name", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="dating-app" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    await userEvent.type(within(form).getByLabelText("Google Cloud region"), "asia-south1");
    const name = within(form).getByLabelText("Name");
    await userEvent.clear(name);
    await userEvent.type(name, "Dating app");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => {
      const saved = mockProjects.find((p) => p.slug === "dating-app");
      expect(saved?.name).toBe("Dating app");
      expect(saved?.settings.default_regions).toEqual({ aws: "ap-south-1", gcp: "asia-south1" });
    });
  });

  it("refuses a region that is not a provider region name", async () => {
    expect(regionError("")).toBeNull();
    expect(regionError("eu-west-1")).toBeNull();
    expect(regionError("EU West")).toMatch(/lowercase/);
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="ops-tooling" />);
    const form = await screen.findByRole("form", { name: "Project settings" });
    await userEvent.type(within(form).getByLabelText("Azure region"), "West Europe");
    await userEvent.click(within(form).getByRole("button", { name: "Save settings" }));
    expect(within(form).getByLabelText("Azure region")).toHaveAttribute("aria-invalid", "true");
    expect(mockProjects.find((p) => p.slug === "ops-tooling")?.settings.default_regions).toBe(
      undefined,
    );
  });
});

describe("delete project", () => {
  it("names the scans it takes", () => {
    expect(deleteSubject("api", undefined)).toBe("api");
    expect(deleteSubject("api", 0)).toBe("api");
    expect(deleteSubject("api", 1)).toBe("api and its 1 scan");
    expect(deleteSubject("api", 6)).toBe("api and its 6 scans");
  });

  it("is not offered without the delete permission", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="payments-edge" />);
    await screen.findByRole("form", { name: "Project settings" });
    expect(screen.queryByRole("button", { name: "Delete project" })).not.toBeInTheDocument();
  });

  it("deletes only after the slug is typed, then leaves for the project list", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="ops-tooling" />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete project" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete ops-tooling?" });
    const confirm = within(dialog).getByRole("button", { name: "Delete ops-tooling" });
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), "ops-tool");
    expect(confirm).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/to confirm/), "ing");
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    await waitFor(() => {
      expect(push).toHaveBeenCalledWith("/atlas-team/projects");
    });
    expect(mockProjects.some((p) => p.slug === "ops-tooling")).toBe(false);
  });
});
