import { act, render, renderHook, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { FlatTable } from "@/components/diagram/FlatTable";
import { ViewSwitch } from "@/components/diagram/ViewSwitch";
import type { ViewMode } from "@/lib/diagram/types";
import { readViewMode, useViewMode, viewModeKey } from "@/lib/diagram/viewMode";
import { styleFor } from "@/lib/lenses";
import { evaluation, graph } from "../../fixtures";

function Harness({ start = "network" as ViewMode }) {
  const [mode, setMode] = useState<ViewMode>(start);
  return (
    <>
      <ViewSwitch value={mode} onChange={setMode} />
      <output>{mode}</output>
    </>
  );
}

describe("ViewSwitch", () => {
  it("is a radio group with only the chosen view in the tab order", () => {
    render(<Harness />);
    const group = screen.getByRole("radiogroup", { name: "Diagram view" });
    const radios = within(group).getAllByRole("radio");
    expect(radios.map((r) => r.textContent)).toEqual([
      "Network",
      "Flow",
      "Load flow",
      "Over time",
      "Requests",
      "Flat",
    ]);
    expect(screen.getByRole("radio", { name: "Network" })).toHaveAttribute("aria-checked", "true");
    expect(radios.filter((r) => r.tabIndex === 0)).toHaveLength(1);
  });

  it("arrow keys, Home and End move the choice and the focus", async () => {
    render(<Harness />);
    screen.getByRole("radio", { name: "Network" }).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByText("flow", { selector: "output" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Flow" })).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("radio", { name: "Flat" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: "Network" })).toHaveAttribute("aria-checked", "true");
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByText("flat", { selector: "output" })).toBeInTheDocument();
  });
});

describe("useViewMode", () => {
  it("remembers the choice per user", () => {
    localStorage.clear();
    const a = renderHook(() => useViewMode("user-a"));
    expect(a.result.current[0]).toBe("network");
    act(() => {
      a.result.current[1]("flat");
    });
    expect(localStorage.getItem(viewModeKey("user-a"))).toBe("flat");
    expect(readViewMode("user-a")).toBe("flat");
    expect(readViewMode("user-b")).toBe("network");
    const again = renderHook(() => useViewMode("user-a"));
    expect(again.result.current[0]).toBe("flat");
  });

  it("ignores a stored value it does not know", () => {
    localStorage.setItem(viewModeKey("u"), "sideways");
    expect(readViewMode("u")).toBe("network");
  });
});

describe("FlatTable", () => {
  const styles = styleFor(["load"], evaluation, graph);
  const setup = (lenses: ["load"] | ["cost"] = ["load"]) => {
    const onSelect = vi.fn();
    render(
      <FlatTable
        view={graph}
        evaluation={evaluation}
        lenses={lenses}
        styles={styles}
        selected="aws_db_instance.main"
        onSelect={onSelect}
      />,
    );
    return onSelect;
  };
  const names = () =>
    screen
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.querySelector("[data-flat-row]")?.getAttribute("data-flat-row"));

  it("lists resources by load, busiest first, without the free ones", () => {
    setup();
    expect(screen.getByRole("columnheader", { name: /Load at peak/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    const list = names();
    expect(list[0]).toBe("aws_db_instance.main");
    expect(list).not.toContain("aws_vpc.main");
    expect(screen.getByText(/free resources not listed/)).toBeInTheDocument();
  });

  it("sorts by a column on its header button, and back", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Resource" }));
    expect(screen.getByRole("columnheader", { name: /Resource/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    const list = names();
    const labels = list.map((a) => graph.resources.find((r) => r.address === a)?.label ?? "");
    expect(labels).toEqual([...labels].sort((x, y) => x.localeCompare(y)));
    await userEvent.click(screen.getByRole("button", { name: "Resource" }));
    expect(screen.getByRole("columnheader", { name: /Resource/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  });

  it("opens on cost under the Cost lens and selects a row by keyboard", async () => {
    const onSelect = setup(["cost"]);
    expect(screen.getByRole("columnheader", { name: /Monthly/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    const row = screen.getAllByRole("row")[1] as HTMLElement;
    const button = within(row).getAllByRole("button")[0] as HTMLElement;
    button.focus();
    await userEvent.keyboard("{Enter}");
    expect(onSelect).toHaveBeenCalled();
  });

  it("shows the free resources on request", async () => {
    setup();
    await userEvent.click(screen.getByRole("button", { name: "Show free resources" }));
    expect(names()).toContain("aws_vpc.main");
  });
});
