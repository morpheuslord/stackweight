/** MOCK FIXTURE. What scales in the sample history, and what differs between two of its scans. */
import type { Scales, ScalingChange } from "../../api/types";
import { ITEMS } from "./data";
import { pricesOf } from "./engine";

/** A part that scales, with nothing special about it but what is given. */
export const scales = (
  address: string,
  about: Partial<Scales> & Pick<Scales, "unit" | "by" | "now" | "low" | "high" | "triggers">,
): Scales => ({
  address,
  members: [],
  warm: 0,
  spot: 0,
  to_zero: false,
  runs_on: [],
  unread: [],
  ...about,
});

const SCALES: Record<string, Parameters<typeof scales>[1]> = {
  resize: {
    unit: "environments",
    by: "the platform",
    now: 3,
    low: 0,
    high: 200,
    to_zero: true,
    triggers: [{ kind: "load", text: "follows the load by itself" }],
  },
  feed: {
    unit: "pods",
    by: "HorizontalPodAutoscaler",
    now: 2,
    low: 2,
    high: 8,
    usd_per_month: "24.5",
    triggers: [{ kind: "rule", text: "CPU over 60%", metric: "cpu", target: 60 }],
  },
  asg: {
    unit: "instances",
    by: "target tracking",
    now: 2,
    low: 1,
    high: 4,
    usd_per_month: "67",
    triggers: [{ kind: "rule", text: "CPU over 60%", metric: "cpu", target: 60 }],
  },
};
/** The branch that moves the base to CDK also lets the feed grow further. */
const MORE_FEED = { scan: 22, high: 12 };

const scale = (item: string, n: number): Scales | null => {
  const s = SCALES[item];
  const { address } = ITEMS[item] ?? {};
  if (!s || !address || !(item in pricesOf(n))) return null;
  return scales(
    address,
    item === "feed" && n === MORE_FEED.scan ? { ...s, high: MORE_FEED.high } : s,
  );
};

export const scalingOf = (n: number, deployment: string): Scales[] =>
  Object.keys(SCALES).flatMap((i) =>
    ITEMS[i]?.deployment === deployment ? (scale(i, n) ?? []) : [],
  );

const range = (s: Scales) => `${String(s.low)} to ${String(s.high)} ${s.unit}`;

export const scalingBetween = (a: number, b: number): ScalingChange[] =>
  Object.keys(SCALES).flatMap((item): ScalingChange[] => {
    const before = scale(item, a);
    const after = scale(item, b);
    const about = { address: ITEMS[item]?.address ?? item, label: ITEMS[item]?.label ?? item };
    if (before && after) {
      const more = (after.high ?? 0) - (before.high ?? 0);
      return more
        ? [
            {
              ...about,
              before,
              after,
              text: `most ${String(before.high)} to ${String(after.high)} ${after.unit}`,
              usd_at_most: String(more * Number(after.usd_per_month ?? 0)),
            },
          ]
        : [];
    }
    if (after)
      return [
        {
          ...about,
          after,
          text: `scales now, ${range(after)}: ${after.triggers[0]?.text ?? ""}`,
        },
      ];
    return before
      ? [{ ...about, before, text: `does not scale any more, was ${range(before)}` }]
      : [];
  });
