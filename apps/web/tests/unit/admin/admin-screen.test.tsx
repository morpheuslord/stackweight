import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AdminScreen, readAdminQuery } from "@/components/admin/AdminScreen";
import { isLastActiveSuperadmin, matchesUser } from "@/components/admin/UsersPanel";
import { renderWithClient } from "../../render";

describe("instance administration", () => {
  it("superadmin sees the price library with each provider's pull", async () => {
    renderWithClient(<AdminScreen />);
    expect(
      await screen.findByRole("heading", { name: "Instance administration" }),
    ).toBeInTheDocument();
    const aws = await screen.findByRole("article", { name: "AWS prices" });
    expect(within(aws).getByText("8,712,406")).toBeInTheDocument();
    expect(within(aws).getByText("AWS Price List bulk files")).toBeInTheDocument();
    const gcp = screen.getByRole("article", { name: "Google Cloud prices" });
    expect(within(gcp).getAllByText("Failed").length).toBeGreaterThan(0);
    expect(within(gcp).getByText(/could not reach the provider/)).toBeInTheDocument();
    expect(within(gcp).getByText(/active snapshot stays in use/)).toBeInTheDocument();
    expect(screen.getByTestId("next-pull")).toHaveTextContent("0 2 * * *");
    const kept = screen.getByRole("table", { name: "Kept price snapshots, newest first" });
    expect(within(kept).getAllByRole("row")).toHaveLength(15);
  });

  it("Pull now queues one provider and shows the pull in progress", async () => {
    renderWithClient(<AdminScreen />);
    const azure = await screen.findByRole("article", { name: "Azure prices" });
    await userEvent.click(within(azure).getByRole("button", { name: "Pull now: Azure prices" }));
    expect(
      await within(azure).findByText(/Pulling from the Azure Retail Prices API/),
    ).toBeInTheDocument();
    expect(within(azure).getByRole("button", { name: "Pull now: Azure prices" })).toBeDisabled();
  });

  it("lists the platforms whose prices are read from their pages, with what was not found", async () => {
    renderWithClient(<AdminScreen />);
    const table = await screen.findByRole("table", {
      name: "Prices of edge, hosting and data platforms",
    });
    expect(
      within(table)
        .getAllByRole("rowheader")
        .map((h) => h.textContent),
    ).toEqual([
      "Cloudflare",
      "Vercel",
      "Netlify",
      "Supabase",
      "Neon",
      "MongoDB Atlas",
      "Upstash",
      "Twingate",
      "Tailscale",
    ]);
    const upstash = within(table).getByRole("row", { name: /^Upstash/ });
    expect(within(upstash).getByText("1 not found on the page")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Pull now: Neon prices" }));
    const neon = within(table).getByRole("row", { name: /^Neon/ });
    expect(await within(neon).findByText("Pulling")).toBeInTheDocument();
  });

  it("pull with options queues jobs for the chosen providers", async () => {
    renderWithClient(<AdminScreen />);
    await screen.findByRole("article", { name: "AWS prices" });
    const form = screen.getByRole("form", { name: "Pull prices" });
    await userEvent.click(within(form).getByRole("checkbox", { name: "AWS" }));
    await userEvent.click(within(form).getByRole("button", { name: "Pull prices" }));
    expect(await within(form).findByText(/Queued 11 jobs/)).toBeInTheDocument();
  });

  it("coverage lists services and regions, and a name opens the search", async () => {
    renderWithClient(<AdminScreen />);
    const services = await screen.findByRole("table", {
      name: "AWS services in the active snapshot",
    });
    expect(within(services).getByText("6,412,880")).toBeInTheDocument();
    expect(
      screen.getByRole("table", { name: "AWS regions in the active snapshot" }),
    ).toBeInTheDocument();
    await userEvent.click(within(services).getByRole("button", { name: "Search AWSELB prices" }));
    const found = await screen.findByRole("table", { name: "Price rows found" });
    expect(within(found).getAllByTestId("price-row")).toHaveLength(2);
    expect(within(found).getByText("ALBL7T3M9Q2K5WXC.JRTCKXETXF")).toBeInTheDocument();
  });

  it("search needs a service, region or SKU, then pages through rows", async () => {
    renderWithClient(<AdminScreen />);
    const form = await screen.findByRole("form", { name: "Search prices" });
    const go = within(form).getByRole("button", { name: "Search" });
    expect(go).toBeDisabled();
    expect(screen.getByText(/A search across every price of a provider/)).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText("Region"), "ap-south-1");
    await userEvent.type(within(form).getByLabelText("Text in an attribute"), "m6i.large");
    await userEvent.click(go);
    const found = await screen.findByRole("table", { name: "Price rows found" });
    expect(within(found).getAllByTestId("price-row")).toHaveLength(2);
    expect(within(found).getByText("Reserved")).toBeInTheDocument();
    expect(within(found).getByText("$0.101")).toBeInTheDocument();
  });

  it("reads a Price used link into the Prices search", () => {
    expect(
      readAdminQuery(
        "?tab=prices&provider=aws&sku=NATB5V3T8Q2K7N9E.JRTCKXETXF&snapshot=0193e4a1-6a5b-7a0e-9d4d-0b1e2a3c4d01",
      ),
    ).toEqual({
      section: "prices",
      priceSearch: {
        provider: "aws",
        sku: "NATB5V3T8Q2K7N9E.JRTCKXETXF",
        snapshot_id: "0193e4a1-6a5b-7a0e-9d4d-0b1e2a3c4d01",
      },
    });
    expect(readAdminQuery("?tab=users")).toEqual({ section: "users", priceSearch: null });
    expect(readAdminQuery("?provider=oracle&sku=x&snapshot=bad")).toEqual({
      section: null,
      priceSearch: null,
    });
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
