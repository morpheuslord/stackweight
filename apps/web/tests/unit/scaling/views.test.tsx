import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, afterEach, describe, expect, it, vi } from "vitest";
import { PartScaling, ScalingView } from "@/components/scaling/ScalingView";
import { peakText, RackList, ScalingChanges } from "@/components/scaling/ScalingChanges";
import { PlayADay, TimeBar } from "@/components/scaling/TimeBar";
import { STAY_MS, usePlay } from "@/components/scaling/usePlay";
import type { Evaluation, Timeline } from "@/lib/api/types";
import { scales, scalingBetween } from "@/lib/mocks/history/scaling";
import { exampleEvaluation, scalingExample } from "@/lib/mocks/scaling";
import { nameOf, partsOf } from "@/lib/scaling";

let evaluation: Evaluation;
let timeline: Timeline;

beforeAll(async () => {
  const shop = scalingExample("scan_scaling-shop");
  if (!shop) throw new Error("fixture");
  evaluation = await exampleEvaluation(shop, "scn_scaling-shop");
  if (!evaluation.timeline) throw new Error("fixture");
  timeline = evaluation.timeline;
});

afterEach(() => {
  vi.useRealTimers();
});

function Bar() {
  const play = usePlay(timeline);
  return play ? <TimeBar play={play} name={nameOf} /> : null;
}

function Whole() {
  const play = usePlay(timeline);
  return play ? (
    <ScalingView
      play={play}
      parts={partsOf(evaluation.scaling, timeline)}
      balancing={evaluation.load.balancing ?? []}
      name={nameOf}
      onSelect={() => undefined}
    />
  ) : null;
}

const strip = () => screen.getByRole("slider", { name: "Moment of the load" });

describe("the time under a map", () => {
  it("starts at rest and says how much changes", () => {
    render(<Bar />);
    expect(strip()).toHaveAttribute("aria-valuetext", "At rest");
    expect(screen.getByRole("status")).toHaveTextContent(/^At rest\. \d+ changes when/);
    expect(screen.getByRole("button", { name: "The change before" })).toBeDisabled();
  });

  it("goes from change to change with the arrow keys, and back to rest with Escape", async () => {
    render(<Bar />);
    strip().focus();
    await userEvent.keyboard("{ArrowRight}");
    const first = strip().getAttribute("aria-valuetext") ?? "";
    expect(first).toMatch(/^00:07\. receipts 8 to 2: follows the load by itself/);
    await userEvent.keyboard("{ArrowRight}{ArrowLeft}");
    expect(strip()).toHaveAttribute("aria-valuetext", first);
    expect(screen.getByRole("status")).toHaveTextContent(/an hour$/);
    await userEvent.keyboard("{Escape}");
    expect(strip()).toHaveAttribute("aria-valuetext", "At rest");
  });

  it("says what still goes on between two changes, or that nothing does", async () => {
    render(<Bar />);
    strip().focus();
    await userEvent.keyboard("{Home}");
    expect(strip().getAttribute("aria-valuetext")).toMatch(/Nothing changes at this moment|still/);
    await userEvent.keyboard("{End}");
    expect(strip()).toHaveAttribute("aria-valuenow", String(timeline.profile.duration_s));
  });

  it("plays by itself until it is paused", () => {
    vi.useFakeTimers();
    render(<Bar />);
    fireEvent.click(screen.getByRole("button", { name: /^Play the load/ }));
    const now = () => Number(strip().getAttribute("aria-valuenow"));
    const at = now();
    // Nobody wants every step of it read aloud.
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "off");
    act(() => {
      vi.advanceTimersByTime(STAY_MS + 10);
    });
    expect(now()).toBeGreaterThan(at);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    const stopped = now();
    act(() => {
      vi.advanceTimersByTime(STAY_MS * 3);
    });
    expect(now()).toBe(stopped);
  });

  it("offers a day where no load over time is set", async () => {
    const onPlay = vi.fn();
    render(<PlayADay parts={3} onPlay={onPlay} />);
    expect(screen.getByText(/^3 parts scale\./)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Play a day" }));
    expect(onPlay).toHaveBeenCalledOnce();
  });
});

describe("what scales, and when", () => {
  it("has each part with its count, its reasons and its changes", async () => {
    render(<Whole />);
    const section = screen.getByRole("region", { name: "What scales, and when" });
    const api = within(section).getAllByText(/4 to 8 instances|2 to 8 instances/)[0];
    expect(api).toBeInTheDocument();
    expect(within(section).getAllByText(/Changes with CPU over 55%/)).not.toHaveLength(0);
    expect(within(section).getAllByText(/fewest requests/)).not.toHaveLength(0);
    const more = within(section).getAllByRole("button", { name: /^Show all \d+ changes$/ })[0];
    if (!more) throw new Error("no long list");
    await userEvent.click(more);
    expect(within(section).getByRole("button", { name: "Show fewer" })).toBeInTheDocument();
  });

  it("is in the inspector with the resource behind each rule", () => {
    const address = "aws_autoscaling_group.api";
    const handed = evaluation.load.balancing?.find((h) => h.address === address);
    render(
      <PartScaling
        parts={partsOf(evaluation.scaling, timeline).get(address) ?? []}
        play={null}
        handed={handed}
      />,
    );
    expect(screen.getByRole("heading", { name: "Scaling" })).toBeInTheDocument();
    expect(screen.getByText("aws_autoscaling_policy.api_cpu")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /^Zones: us-east-1a 50%/ })).toBeInTheDocument();
  });
});

describe("two versions and deployments", () => {
  it("draws what scales differently, with what it can cost", () => {
    render(<ScalingChanges changes={scalingBetween(21, 22)} />);
    const row = screen.getByRole("listitem");
    expect(row).toHaveTextContent("feed service");
    expect(row).toHaveTextContent("most 8 to 12 pods");
    expect(row).toHaveTextContent("up to $98 more a month at its most");
    expect(within(row).getByRole("img", { name: /before: 2 pods.*most 8/ })).toBeInTheDocument();
    expect(within(row).getByRole("img", { name: /after: 2 pods.*most 12/ })).toBeInTheDocument();
  });

  it("says when a part didn't scale before, and nothing when nothing differs", () => {
    const { container, rerender } = render(<ScalingChanges changes={scalingBetween(20, 21)} />);
    expect(screen.getByText("doesn't scale")).toBeInTheDocument();
    rerender(<ScalingChanges changes={scalingBetween(21, 21)} />);
    expect(container).toBeEmptyDOMElement();
    expect(peakText("-12.4")).toBe("up to $12 less a month at its most");
    expect(peakText(null)).toBe("");
  });

  it("lists what scales in a deployment, and how many more", () => {
    const some = ["a", "b", "c"].map((n) =>
      scales(`aws_ecs_service.${n}`, {
        unit: "tasks",
        by: "target tracking",
        now: 2,
        low: 1,
        high: 4,
        triggers: [{ kind: "rule", text: "CPU over 60%" }],
      }),
    );
    render(<RackList scales={some} labels={nameOf} most={2} />);
    const list = screen.getByRole("list", { name: "What scales here" });
    expect(
      within(list)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([
      expect.stringContaining("a 1 to 4 tasks"),
      expect.stringContaining("b 1 to 4 tasks"),
      "and 1 more",
    ]);
  });
});
