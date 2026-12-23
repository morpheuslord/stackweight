import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import {
  LOAD_FLOW_EXPLAINER,
  LoadFlowLegend,
  TraceSwitch,
} from "@/components/diagram/loadflow/LoadFlowLegend";

function Harness() {
  const [traced, setTraced] = useState<string | null>(null);
  return (
    <>
      <LoadFlowLegend peakFactor={2} />
      <TraceSwitch
        drivers={["images_per_user", "messages_per_user"]}
        traced={traced}
        onTrace={setTraced}
      />
      <output>{traced ?? "all"}</output>
    </>
  );
}

describe("LoadFlowLegend and TraceSwitch", () => {
  it("explains the flow and the marks", () => {
    render(<Harness />);
    expect(screen.getByText(LOAD_FLOW_EXPLAINER)).toBeInTheDocument();
    expect(LOAD_FLOW_EXPLAINER).toMatch(/Thicker lines carry more requests\.$/);
    expect(screen.getByText(/utilisation at peak \(×2\)/)).toBeInTheDocument();
    expect(screen.getByText("top bottlenecks")).toBeInTheDocument();
  });

  it("traces one driver from a keyboard radio group", async () => {
    render(<Harness />);
    const group = screen.getByRole("radiogroup", { name: "Trace" });
    expect(group).toBeInTheDocument();
    const all = screen.getByRole("radio", { name: "All traffic" });
    expect(all).toHaveAttribute("aria-checked", "true");
    all.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByText("images_per_user", { selector: "output" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "images_per_user" })).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(screen.getByText("messages_per_user", { selector: "output" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "All traffic" }));
    expect(screen.getByText("all", { selector: "output" })).toBeInTheDocument();
  });

  it("has nothing to trace without drivers", () => {
    render(<TraceSwitch drivers={[]} traced={null} onTrace={() => undefined} />);
    expect(screen.queryByRole("radiogroup")).toBeNull();
  });
});
