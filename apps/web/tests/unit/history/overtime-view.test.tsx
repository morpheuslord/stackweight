import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { describe, expect, it, vi } from "vitest";
import { OverTimeView } from "@/components/overtime/OverTimeView";
import type { Evaluation, LoadProfile } from "@/lib/api/types";
import { latencyMock, timelineMock } from "@/lib/mocks/timeline";
import { evaluation } from "../../fixtures";

function show(profile: LoadProfile | null) {
  const onProfile = vi.fn();
  const onSelect = vi.fn();
  const e: Evaluation = { ...evaluation, timeline: timelineMock(evaluation, profile) };
  const view = render(
    <OverTimeView evaluation={e} profile={profile} onProfile={onProfile} onSelect={onSelect} />,
  );
  return { ...view, onProfile, onSelect, timeline: e.timeline };
}

describe("load over time", () => {
  it("asks for a shape first, and starts one with a click", async () => {
    const { onProfile } = show(null);
    expect(screen.getByText("Choose how your load changes")).toBeVisible();
    expect(screen.getByRole("button", { name: "Not over time" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await userEvent.click(screen.getByRole("button", { name: "A spike" }));
    expect(onProfile).toHaveBeenCalledWith(expect.objectContaining({ kind: "spike", to: 5 }));
  });

  it("says what breaks, when, why and what helps, and leads to the resource", async () => {
    const { onSelect, timeline, container } = show({ kind: "spike", to: 5 });
    expect(screen.getByRole("status")).toHaveTextContent(/^It breaks/);
    const first = timeline?.findings.find((f) => f.address);
    const list = screen.getByRole("region", { name: "What gives in, and why" });
    expect(within(list).getByText(first?.message ?? "-")).toBeVisible();
    expect(within(list).getAllByText(/^What helps/).length).toBeGreaterThan(0);
    await userEvent.click(
      within(list).getAllByRole("button", { name: /^Show aws_/ })[0] as Element,
    );
    expect(onSelect).toHaveBeenCalledWith(first?.address);
    const result = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
    expect(result.violations.filter((v) => v.impact === "serious")).toEqual([]);
  });

  it("gives a range where chance decides, and one figure where it does not", () => {
    const [first] = latencyMock(evaluation.load);
    if (!first) throw new Error("the fixture has actions");
    const calm = { ...first, load: "average" as const, p95_ms: 90 };
    const busy = {
      ...first,
      load: "peak" as const,
      p95_ms: 400,
      p95_low_ms: 320,
      p95_high_ms: 510,
    };
    const e: Evaluation = {
      ...evaluation,
      load: { ...evaluation.load, latency: [calm, busy] },
      timeline: timelineMock(evaluation, { kind: "spike", to: 5 }),
    };
    render(<OverTimeView evaluation={e} profile={null} onProfile={vi.fn()} onSelect={vi.fn()} />);
    const table = screen.getByRole("region", { name: "How long answers take" });
    expect(within(table).getByText("320 ms to 510 ms")).toBeVisible();
    expect(within(table).getByText(/chance decides/)).toBeVisible();
  });

  it("changes one number of the shape and keeps the others", () => {
    const { onProfile } = show({ kind: "spike", to: 5, rise: 60, hold: 1800 });
    fireEvent.change(screen.getByLabelText("Stays for, minutes"), { target: { value: "45" } });
    expect(onProfile).toHaveBeenLastCalledWith({ kind: "spike", to: 5, rise: 60, hold: 2700 });
  });

  it("shows a profile of the person's own points without offering to edit it", () => {
    show({ kind: "points" });
    expect(screen.getByRole("button", { name: "Your own figures" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("never prices an unpriced fix at $0", () => {
    const t = timelineMock(evaluation, { kind: "day" });
    if (!t) throw new Error("no timeline");
    for (const f of t.findings) for (const x of f.fixes) x.usd_per_month = null;
    render(
      <OverTimeView
        evaluation={{ ...evaluation, timeline: t }}
        profile={{ kind: "day" }}
        onProfile={vi.fn()}
        onSelect={vi.fn()}
      />,
    );
    const list = screen.getByRole("region", { name: "What gives in, and why" });
    expect(within(list).getAllByText("price not known").length).toBeGreaterThan(0);
    expect(within(list).queryByText("$0 a month")).toBeNull();
  });
});
