import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChartsDock } from "@/components/charts/ChartsDock";
import { CalcProgressView } from "@/components/ui/CalcProgress";
import { UploadProgress } from "@/components/upload/UploadProgress";
import { toCalcProgress } from "@/lib/api/sse";
import { playProgress } from "@/lib/mocks/progress";
import {
  describeStep,
  EtaEstimator,
  formatEta,
  percentDone,
  progressText,
  type CalcProgress,
} from "@/lib/progress";
import { evaluation, graph } from "../fixtures";
import { renderWithClient } from "../render";

vi.mock("@/components/charts/EChart", () => ({
  EChart: ({ title }: { title: string }) => <figure aria-label={title} />,
}));

const SWEEP: CalcProgress = {
  step: "sweep",
  message: "Load sweep: point 7 of 20",
  fraction: 0.35,
  done: 6,
  total: 20,
  eta_seconds: 12,
};

describe("progress words", () => {
  it("names the running step with its counts", () => {
    expect(describeStep("sweep", 6, 20)).toBe("Load sweep: point 7 of 20");
    expect(describeStep("sweep", 20, 20)).toBe("Load sweep: point 20 of 20");
    expect(describeStep("saturation", 0, 4)).toBe("Finding saturation points: check 1 of 4");
    expect(describeStep("pricing", 312, 500)).toBe("Pricing: 312 of 500 resources");
    expect(describeStep("load", 0, 1)).toBe("Routing the load");
  });

  it.each([
    [null, null],
    [1.9, null],
    [Number.POSITIVE_INFINITY, null],
    [2, "about 2 s left"],
    [12, "about 10 s left"],
    [13, "about 15 s left"],
    [75, "about 1 min left"],
  ])("formats %s seconds left as %s", (seconds, text) => {
    expect(formatEta(seconds)).toBe(text);
  });

  it("joins the step and the time left", () => {
    expect(progressText(SWEEP)).toBe("Load sweep: point 7 of 20, about 10 s left");
    expect(progressText({ ...SWEEP, eta_seconds: 1 })).toBe("Load sweep: point 7 of 20");
    expect(percentDone(SWEEP)).toBe(35);
    expect(percentDone({ ...SWEEP, fraction: null })).toBeNull();
    expect(percentDone(null)).toBeNull();
  });

  it("estimates the time left once there is enough to go on", () => {
    let now = 0;
    const eta = new EtaEstimator(() => now);
    now = 0.2;
    expect(eta.update(0.1)).toBeNull();
    now = 1;
    expect(eta.update(0.25)).toBeCloseTo(3);
    expect(eta.update(1)).toBe(0);
  });
});

describe("server events", () => {
  it("turns evaluating and queued events into progress, and ignores the rest", () => {
    const base = { message: "x", progress: 0.5, step: null, done: null, total: null, at: "" };
    expect(
      toCalcProgress({ ...base, stage: "evaluating", step: "pricing", eta_seconds: 3 }),
    ).toMatchObject({ step: "pricing", fraction: 0.5, eta_seconds: 3 });
    expect(toCalcProgress({ ...base, stage: "queued", eta_seconds: null })?.fraction).toBeNull();
    expect(toCalcProgress({ ...base, stage: "done", eta_seconds: null })).toBeNull();
  });
});

describe("mock progress", () => {
  it("plays every step in order with a rising fraction", async () => {
    const seen: CalcProgress[] = [];
    await playProgress({ resources: 12, checks: 2, sweepPoints: 3 }, 0, (p) => seen.push(p));
    expect([...new Set(seen.map((p) => p.step))]).toEqual([
      "scenario",
      "load",
      "saturation",
      "pricing",
      "sweep",
    ]);
    const fractions = seen.map((p) => p.fraction ?? 0);
    expect(fractions).toEqual([...fractions].sort((a, b) => a - b));
    expect(seen.at(-1)?.message).toBe("Load sweep: point 3 of 3");
    expect(seen.find((p) => p.step === "pricing")?.message).toMatch(
      /^Pricing: \d+ of 12 resources$/,
    );
  });
});

describe("progress display", () => {
  it("is a progressbar with the percentage and the words", () => {
    render(<CalcProgressView progress={SWEEP} label="Evaluation progress" />);
    const bar = screen.getByRole("progressbar", { name: "Evaluation progress" });
    expect(bar).toHaveAttribute("aria-valuenow", "35");
    expect(bar).toHaveAttribute(
      "aria-valuetext",
      "35%, Load sweep: point 7 of 20, about 10 s left",
    );
    expect(screen.getByText(/Load sweep: point 7 of 20, about 10 s left/)).toBeInTheDocument();
  });

  it("is indeterminate before the first report", () => {
    render(<CalcProgressView progress={null} label="Evaluation progress" idle="Updating" />);
    const bar = screen.getByRole("progressbar", { name: "Evaluation progress" });
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar).toHaveAttribute("aria-valuetext", "Updating");
  });

  it("shows the baseline's step while the upload evaluates", () => {
    render(
      <UploadProgress
        progress={{
          file_name: "stack.zip",
          size_bytes: 1_000_000,
          uploaded_bytes: 1_000_000,
          scan_number: 16,
          started_at: "",
          stages: [
            { id: "uploaded", label: "Uploaded", state: "done" },
            { id: "evaluating", label: "Evaluating", state: "active" },
          ],
          calc: SWEEP,
        }}
      />,
    );
    expect(
      screen.getByRole("progressbar", { name: "Baseline evaluation progress" }),
    ).toHaveAttribute("aria-valuenow", "35");
    // Bytes (1) + one stage done (1) + 0.35 of the evaluating stage, over three parts.
    expect(screen.getByRole("progressbar", { name: "Scan 16 progress" })).toHaveAttribute(
      "aria-valuenow",
      "78",
    );
  });

  it("shows the sweep's progress in the charts while it is computed", () => {
    const pending = {
      ...evaluation,
      sweep_status: "pending" as const,
      load: { ...evaluation.load, sweep: null },
    };
    renderWithClient(
      <ChartsDock
        evaluation={pending}
        view={graph}
        comparison={null}
        sweepProgress={SWEEP}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByRole("progressbar", { name: "Load sweep progress" })).toHaveAttribute(
      "aria-valuenow",
      "35",
    );
  });

  it("says why there is no sweep without load definitions", () => {
    const none = {
      ...evaluation,
      sweep_status: "unavailable" as const,
      load: { ...evaluation.load, sweep: null },
    };
    renderWithClient(
      <ChartsDock evaluation={none} view={graph} comparison={null} onClose={vi.fn()} />,
    );
    expect(screen.getByText(/no load definitions/)).toBeInTheDocument();
  });
});
