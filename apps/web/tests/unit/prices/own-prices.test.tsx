import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AdminScreen } from "@/components/admin/AdminScreen";
import { Inspector } from "@/components/inspector/Inspector";
import { LineItems } from "@/components/inspector/LineItems";
import { ProjectSettingsScreen } from "@/components/settings/ProjectSettingsScreen";
import { useEvaluation } from "@/lib/api/hooks/scans";
import { createJsonClient } from "@/lib/api/json-client";
import { createHttpOwnPrices, ownPrices } from "@/lib/api/own-prices-source";
import type { OwnPriceIn, Permission } from "@/lib/api/types";
import { mockOwnPrices, resetMockOwnPrices, withOwnPrices } from "@/lib/mocks/own-prices";
import {
  ownPriceErrors,
  ownPriceFor,
  ownPriceText,
  toOwnPrice,
  type OwnPriceDraft,
} from "@/lib/own-prices";
import { fakeServer } from "../api/fake-server";
import { baseline, evaluation, graph } from "../../fixtures";
import { renderWithClient } from "../../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({}),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

const PROJECT = "prj_7f3a";
const BACKUP = "Backup storage over free tier";
const noop = () => undefined;

const draft: OwnPriceDraft = {
  type: "aws_db_instance",
  component: "backup",
  region: "",
  amount: "0.095",
  currency: "USD",
  usdRate: "",
  unit: "GB",
  per: "1",
  note: "The price page",
  replaces: false,
};

const price: OwnPriceIn = {
  type: "aws_db_instance",
  component: "backup",
  region: null,
  amount: "5",
  unit: "month",
  per: "1",
  currency: "USD",
  usd_rate: null,
  note: "Our bill of November",
  replaces: false,
};

beforeEach(resetMockOwnPrices);

/** The inspector over the live mock evaluation, as the workspace draws it. */
function Scan({ address, permissions }: { address: string; permissions: Permission[] }) {
  const evaluation = useEvaluation(graph.scan_id, baseline.id, baseline).data;
  return evaluation ? (
    <Inspector
      view={graph}
      evaluation={evaluation}
      address={address}
      overrides={{}}
      canEdit
      onOverride={noop}
      onToggle={noop}
      project={{ id: PROJECT, my_permissions: permissions }}
    />
  ) : null;
}

async function openCost(
  address = "aws_db_instance.main",
  permissions: Permission[] = ["project.settings.update"],
) {
  const view = renderWithClient(<Scan address={address} permissions={permissions} />);
  await userEvent.click(await screen.findByRole("tab", { name: "Cost" }));
  return view;
}

const rowOf = (text: string): HTMLElement => {
  const row = screen.getByText(text, { exact: false, selector: "td" }).closest("tr");
  if (!row) throw new Error(`no row ${text}`);
  return row;
};

async function serious(container: HTMLElement) {
  const { violations } = await axe.run(container, {
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  return violations.filter((v) => v.impact === "serious" || v.impact === "critical");
}

describe("own price text", () => {
  it("says what is wrong, field by field", () => {
    expect(ownPriceErrors(draft)).toEqual({});
    expect(ownPriceErrors({ ...draft, amount: "0" })).toEqual({});
    for (const amount of ["", "1,5", "-1", "1e3", "abc", "."])
      expect(ownPriceErrors({ ...draft, amount }).amount).toMatch(/Enter a number/);
    expect(ownPriceErrors({ ...draft, per: "0" }).per).toMatch(/above 0/);
    expect(ownPriceErrors({ ...draft, note: "  " }).note).toMatch(/where the price comes from/);
    expect(ownPriceErrors({ ...draft, note: "x".repeat(501) }).note).toMatch(/500/);
    expect(ownPriceErrors({ ...draft, type: "" }).type).toBeDefined();
    expect(ownPriceErrors({ ...draft, region: "Mumbai" }).region).toBeDefined();
    expect(ownPriceErrors({ ...draft, currency: "EU" }).currency).toBeDefined();
    expect(ownPriceErrors({ ...draft, currency: "INR" }).usdRate).toBe(
      "Enter how many INR one US dollar buys.",
    );
    expect(ownPriceErrors({ ...draft, currency: "INR", usdRate: "85" })).toEqual({});
    // The price of a whole resource has no quantity to multiply.
    expect(ownPriceErrors({ ...draft, component: "" }).unit).toMatch(/by the hour/);
    expect(ownPriceErrors({ ...draft, component: "", unit: "hour" })).toEqual({});
  });

  it("sends decimals as text and blanks as null", () => {
    expect(toOwnPrice({ ...draft, amount: ".50", usdRate: "85", component: " " })).toMatchObject({
      amount: "0.50",
      component: null,
      region: null,
      usd_rate: null,
    });
    expect(toOwnPrice({ ...draft, currency: "INR", usdRate: "85" }).usd_rate).toBe("85");
  });

  it("reads as a price, and the one for the region wins", () => {
    expect(ownPriceText(price)).toBe("5 USD per month");
    expect(
      ownPriceText({ amount: "1234.500", currency: "INR", per: "1000", unit: "requests" }),
    ).toBe("1,234.5 INR per 1,000 requests");
    const here = { ...price, region: "ap-south-1" };
    const found = (region: string | null) =>
      ownPriceFor([price, here], "aws_db_instance", "backup", region);
    expect(found("ap-south-1")).toBe(here);
    expect(found("us-east-1")).toBe(price);
    expect(ownPriceFor([here], "aws_db_instance", "backup", "us-east-1")).toBeUndefined();
  });
});

describe("own prices of a cost line", () => {
  it("enters a price on a line without one; the line then says it is yours", async () => {
    await openCost();
    const button = screen.getByRole("button", { name: `Enter a price for ${BACKUP}` });
    await userEvent.click(button);
    const dialog = await screen.findByRole("dialog", { name: "Enter a price" });
    const amount = within(dialog).getByLabelText("Amount");
    expect(amount).toHaveFocus();
    expect(within(dialog).queryByRole("switch", { name: /pulled price/ })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(within(dialog).getByText("Enter a number, for example 0.05.")).toBeInTheDocument();
    await waitFor(() => {
      expect(amount).toHaveFocus();
    });
    await userEvent.type(amount, "425");
    const currency = within(dialog).getByLabelText("Currency");
    await userEvent.clear(currency);
    await userEvent.type(currency, "inr");
    await userEvent.type(within(dialog).getByLabelText("INR per US dollar"), "85");
    await userEvent.type(within(dialog).getByLabelText("Where the price comes from"), "Our bill");
    await userEvent.click(
      within(dialog).getByRole("switch", { name: "Only in this region, ap-south-1" }),
    );
    expect(await serious(dialog)).toEqual([]);
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await screen.findByText("Your price")).toBeInTheDocument();
    expect(mockOwnPrices(PROJECT)).toEqual([
      expect.objectContaining({
        type: "aws_db_instance",
        component: "backup",
        region: "ap-south-1",
        amount: "425",
        currency: "INR",
        usd_rate: "85",
        unit: "month",
        per: "1",
        note: "Our bill",
        replaces: false,
      }),
    ]);
    const row = rowOf(BACKUP);
    expect(within(row).getByText("$5.00")).toBeInTheDocument();
    // The button is gone; the focus stays with the lines.
    await waitFor(() => {
      expect(screen.getByRole("group", { name: "Cost lines" })).toHaveFocus();
    });
    await userEvent.click(within(row).getByText("Price used"));
    expect(within(row).getByText("425 INR per month")).toBeInTheDocument();
    expect(within(row).getByText("Our bill")).toBeInTheDocument();
    expect(within(row).getByText(/^by cj@atlas\.example on \d{4}-\d\d-\d\d$/)).toBeInTheDocument();
    expect(within(row).queryByText("Instead of the pulled price")).not.toBeInTheDocument();
    await userEvent.click(
      await within(row).findByRole("button", { name: `Change your price for ${BACKUP}` }),
    );
    const change = await screen.findByRole("dialog", { name: "Change your price" });
    expect(within(change).getByLabelText("Amount")).toHaveValue("425");
    expect(within(change).getByRole("switch", { name: /Only in this region/ })).toBeChecked();
  });

  it("uses a price instead of the pulled one, and goes back when it is removed", async () => {
    await openCost();
    const storage = "Storage 100 GB gp3, Multi-AZ";
    await userEvent.click(within(rowOf(storage)).getByText("Price used"));
    const button = screen.getByRole("button", { name: `Use my own price for ${storage}` });
    await userEvent.click(button);
    await userEvent.keyboard("{Escape}");
    await waitFor(() => {
      expect(button).toHaveFocus();
    });
    await userEvent.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog", { name: "Enter a price" });
    expect(
      within(dialog).getByRole("switch", { name: "Use instead of the pulled price" }),
    ).toBeChecked();
    await userEvent.type(within(dialog).getByLabelText("Amount"), "10");
    await userEvent.type(within(dialog).getByLabelText("Where the price comes from"), "Contract");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await screen.findByText("Your price")).toBeInTheDocument();
    const row = rowOf(storage);
    expect(within(row).getByText("$10.00")).toBeInTheDocument();
    await userEvent.click(within(row).getByText("Price used"));
    expect(within(row).getByText("Instead of the pulled price")).toBeInTheDocument();
    await userEvent.click(
      await within(row).findByRole("button", { name: `Remove your price for ${storage}` }),
    );
    const confirm = await screen.findByRole("dialog", { name: "Remove this price?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Remove price" }));
    await waitFor(() => {
      expect(screen.queryByText("Your price")).not.toBeInTheDocument();
    });
    expect(within(rowOf(storage)).getByText("$23.00")).toBeInTheDocument();
  });

  it("prices a whole resource that has no cost lines, by the hour or month", async () => {
    renderWithClient(
      <LineItems
        items={[]}
        note={{
          address: "aws_mskconnect_connector.sync",
          component_id: null,
          code: "not_in_catalog",
          message: "Stackweight has no prices for this type yet.",
          usage_keys: [],
        }}
        resource={{
          projectId: PROJECT,
          type: "aws_mskconnect_connector",
          region: null,
          canPrice: true,
        }}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Enter a price" }));
    const dialog = await screen.findByRole("dialog", { name: "Enter a price" });
    const unit = within(dialog).getByLabelText("Unit");
    expect(
      within(unit)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["hour", "month"]);
    await userEvent.selectOptions(unit, "hour");
    await userEvent.type(within(dialog).getByLabelText("Amount"), "0.1");
    await userEvent.type(within(dialog).getByLabelText("Where the price comes from"), "Quote");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    await waitFor(() => {
      expect(mockOwnPrices(PROJECT)[0]).toMatchObject({ component: null, unit: "hour" });
    });
    // The estimate then has one line for it.
    const first = graph.resources[0];
    if (!first) throw new Error("no resource");
    const address = "aws_mskconnect_connector.sync";
    const sync = {
      ...first,
      address,
      type: "aws_mskconnect_connector",
      free: false,
      derived: null,
    };
    const bare = {
      ...evaluation,
      estimate: {
        ...evaluation.estimate,
        resources: {
          ...evaluation.estimate.resources,
          [address]: { state: "unpriced" as const, monthly: 0, reason: "no_cost_model" },
        },
      },
    };
    const { estimate } = withOwnPrices(bare, { ...graph, resources: [sync] });
    expect(estimate.line_items.at(-1)).toMatchObject({ component_id: "own_price", monthly: 73 });
    expect(estimate.resources[address]).toEqual({ state: "priced", monthly: 73, reason: null });
    expect(estimate.total_monthly).toBeCloseTo(evaluation.estimate.total_monthly + 73);
  });

  it("offers nothing without the permission, but still marks an own price", async () => {
    await ownPrices.add(PROJECT, price);
    await openCost("aws_db_instance.main", ["project.read", "scan.read"]);
    const row = rowOf(BACKUP);
    expect(within(row).getByText("Your price")).toBeInTheDocument();
    for (const summary of screen.getAllByText("Price used")) await userEvent.click(summary);
    expect(within(row).getByText("Our bill of November")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /price/i })).not.toBeInTheDocument();
  });
});

describe("own prices of a project", () => {
  it("lists, adds, changes and removes them in the settings", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="dating-app" />);
    const section = await screen.findByRole("region", { name: "Own prices" });
    expect(await within(section).findByText(/No own prices/)).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Add price" }));
    let dialog = await screen.findByRole("dialog", { name: "Enter a price" });
    await userEvent.type(within(dialog).getByLabelText("Resource type"), "aws_db_instance");
    await userEvent.type(within(dialog).getByLabelText("Charge"), "backup");
    const unit = within(dialog).getByLabelText("Unit");
    await userEvent.clear(unit);
    await userEvent.type(unit, "GB");
    await userEvent.type(within(dialog).getByLabelText("Amount"), "95");
    const per = within(dialog).getByLabelText("For how many units");
    await userEvent.clear(per);
    await userEvent.type(per, "1000");
    await userEvent.type(within(dialog).getByLabelText("Where the price comes from"), "Contract");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await within(section).findByText("95 USD per 1,000 GB")).toBeInTheDocument();
    expect(within(section).getByText("Every region")).toBeInTheDocument();
    expect(await serious(section)).toEqual([]);

    // The same charge again is refused, and the form keeps what was typed.
    await userEvent.click(within(section).getByRole("button", { name: "Add price" }));
    dialog = await screen.findByRole("dialog", { name: "Enter a price" });
    await userEvent.type(within(dialog).getByLabelText("Resource type"), "aws_db_instance");
    await userEvent.type(within(dialog).getByLabelText("Charge"), "backup");
    await userEvent.type(within(dialog).getByLabelText("Amount"), "1");
    await userEvent.type(within(dialog).getByLabelText("Where the price comes from"), "Again");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(/already/);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await userEvent.click(within(section).getByRole("button", { name: /^Change the price of/ }));
    dialog = await screen.findByRole("dialog", { name: "Change your price" });
    expect(within(dialog).getByLabelText("Unit")).toHaveAttribute("readonly");
    const amount = within(dialog).getByLabelText("Amount");
    await userEvent.clear(amount);
    await userEvent.type(amount, "90");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await within(section).findByText("90 USD per 1,000 GB")).toBeInTheDocument();

    await userEvent.click(within(section).getByRole("button", { name: /^Remove the price of/ }));
    dialog = await screen.findByRole("dialog", { name: "Remove this price?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove price" }));
    expect(await within(section).findByText(/No own prices/)).toBeInTheDocument();
    await waitFor(() => {
      expect(within(section).getByRole("heading", { name: "Own prices" })).toHaveFocus();
    });
  });

  it("is read only without the permission", async () => {
    renderWithClient(<ProjectSettingsScreen org="atlas-team" slug="analytics-gcp" />);
    const section = await screen.findByRole("region", { name: "Own prices" });
    expect(await within(section).findByText(/Only maintainers can enter one/)).toBeInTheDocument();
    expect(within(section).queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("own prices of every project", () => {
  it("shows whose they are, and lets an administrator change and remove them", async () => {
    renderWithClient(<AdminScreen />);
    const section = await screen.findByRole("region", { name: "Own prices" });
    const table = await within(section).findByRole("table");
    expect(within(table).getByText("atlas-team")).toBeInTheDocument();
    expect(within(table).getByText("42,500 INR per month")).toBeInTheDocument();
    expect(within(table).getByText("Whole resource")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: /^Change the price of/ }));
    let dialog = await screen.findByRole("dialog", { name: "Change your price" });
    const amount = within(dialog).getByLabelText("Amount");
    await userEvent.clear(amount);
    await userEvent.type(amount, "40000");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save price" }));
    expect(await within(section).findByText("40,000 INR per month")).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: /^Remove the price of/ }));
    dialog = await screen.findByRole("dialog", { name: "Remove this price?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove price" }));
    expect(await within(section).findByText(/Nobody has entered/)).toBeInTheDocument();
  });
});

describe("own prices over HTTP", () => {
  it("calls the paths of the server", async () => {
    const out = { ...price, id: "p 1", entered_by: null, entered_on: null };
    const { fetch, requests } = fakeServer({
      "GET /api/v1/projects/a/own-prices": { body: [out] },
      "POST /api/v1/projects/a/own-prices": { status: 201, body: out },
      "PUT /api/v1/projects/a/own-prices/p%201": { body: out },
      "DELETE /api/v1/projects/a/own-prices/p%201": { status: 204 },
      "GET /api/v1/pricing/own": { body: [] },
      "PUT /api/v1/pricing/own/a/p%201": { body: out },
      "DELETE /api/v1/pricing/own/a/p%201": { status: 204 },
    });
    const source = createHttpOwnPrices(
      createJsonClient({ baseUrl: "http://sw.test", fetch, cookies: () => "" }),
    );
    expect(await source.list("a")).toEqual([out]);
    expect(await source.add("a", price)).toEqual(out);
    await source.change("a", "p 1", price);
    await source.remove("a", "p 1");
    expect(await source.all()).toEqual([]);
    await source.changeAny("a", "p 1", price);
    await source.removeAny("a", "p 1");
    expect(requests).toHaveLength(7);
    expect(requests[1]?.body).toEqual(price);
  });
});
