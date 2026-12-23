import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { Inspector } from "@/components/inspector/Inspector";
import type { LensId } from "@/lib/lenses/types";
import { evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

const noop = () => undefined;

function Harness({ start, lenses = ["load"] }: { start: string | null; lenses?: LensId[] }) {
  const [address, setAddress] = useState<string | null>(start);
  return (
    <>
      <Inspector
        view={graph}
        evaluation={evaluation}
        address={address}
        overrides={{}}
        canEdit
        onOverride={noop}
        onToggle={noop}
        lenses={lenses}
        onSelect={setAddress}
        onClose={() => {
          setAddress(null);
        }}
      />
      <output>{address ?? "none"}</output>
    </>
  );
}

describe("Inspector whole-stack summary", () => {
  it("shows the active view's summary when nothing is selected", () => {
    renderWithClient(<Harness start={null} lenses={["cost"]} />);
    expect(screen.getByRole("heading", { level: 2, name: "Cost across the stack" })).toBeVisible();
    expect(screen.getByTestId("summary-lead-Cost")).toHaveTextContent(/^At least \$897 a month/);
    expect(screen.getByRole("heading", { name: "Not priced, and why" })).toBeVisible();
    expect(screen.queryByRole("tablist", { name: "What the inspector shows" })).toBeNull();
  });

  it("shows one summary per combined view, in the switcher's order", () => {
    renderWithClient(<Harness start={null} lenses={["division", "load"]} />);
    expect(screen.getByRole("heading", { level: 2, name: "The whole stack" })).toBeVisible();
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Load",
      "Division",
    ]);
  });

  it("switches between the selection and the whole stack, by keyboard too", async () => {
    renderWithClient(<Harness start="aws_db_instance.main" lenses={["bottlenecks"]} />);
    expect(screen.getByRole("heading", { level: 2, name: "db primary" })).toBeVisible();
    expect(screen.getByTestId("resource-summary")).toHaveTextContent(
      /A database \(RDS, db\.t3\.medium\) in private a, az a\./,
    );
    const resourceTab = screen.getByRole("tab", { name: "Selected resource" });
    expect(resourceTab).toHaveAttribute("aria-selected", "true");
    resourceTab.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Whole stack" })).toHaveFocus();
    expect(screen.getByTestId("summary-lead-Bottlenecks")).toHaveTextContent(
      /^db primary \(database\) runs out of writes per second first/,
    );
  });

  it("selects a resource named in the text, and shows it", async () => {
    renderWithClient(<Harness start={null} lenses={["load"]} />);
    const busiest = screen.getByRole("heading", { name: "Busiest parts at peak" })
      .nextElementSibling as HTMLElement;
    await userEvent.click(within(busiest).getByRole("button", { name: "api-1" }));
    expect(screen.getByText("aws_instance.api[0]", { selector: "output" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "api-1" })).toBeVisible();
  });

  it("keeps the raw figures behind an expander", async () => {
    renderWithClient(<Harness start={null} lenses={["load"]} />);
    const toggle = screen.getByText(/The figures behind this/);
    const details = toggle.closest("details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    await userEvent.click(toggle);
    expect(details.open).toBe(true);
    expect(within(details).getByRole("table", { name: "Load at peak, by resource" })).toBeVisible();
  });

  it("closing the selection shows the summary", async () => {
    renderWithClient(<Harness start="aws_lb.public" />);
    await userEvent.click(screen.getByRole("button", { name: "Close the inspector" }));
    expect(screen.getByRole("heading", { level: 2, name: "Load across the stack" })).toBeVisible();
  });
});
