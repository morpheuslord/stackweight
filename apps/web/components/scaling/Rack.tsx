"use client";

import { useId } from "react";
import { cn } from "@/lib/cn";
import {
  changeText,
  countText,
  isFull,
  rackWords,
  slotsOf,
  way,
  type Rack as RackState,
  type SlotState,
} from "@/lib/scaling";

const SIZES = {
  sm: { w: 4.5, h: 12, gap: 2, feed: 0, line: 1 },
  md: { w: 8, h: 16, gap: 3, feed: 12, line: 1 },
  lg: { w: 14, h: 32, gap: 5, feed: 24, line: 1.25 },
} as const;

export type RackSize = keyof typeof SIZES;

/** Room at the right end for what closes the rack, and under it for the bracket. */
const END = 7;
const FOOT = 5;

/**
 * A part that scales, drawn as a rack: a slot for each instance it may have. Solid is ready, a
 * slot that fills from the bottom is starting, a hatched one that empties is leaving, a dashed
 * one is wanted and has no machine to run on, a crossed one doesn't work, a thin one is room. At
 * rest a grey one is what scaling adds until the peak.
 * The heavy line underneath marks those that are always there. Two bars close the rack when
 * nothing more can come; three dots leave it open when there is no limit.
 */
export function Rack({
  rack,
  size = "sm",
  feed = false,
  bare = false,
  each: shared,
  label,
  className,
}: {
  rack: RackState;
  size?: RackSize;
  /** Draw how the requests divide between the instances that are ready. */
  feed?: boolean;
  /** Only the slots, for a legend. */
  bare?: boolean;
  /** Instances a slot stands for, when racks are read against each other. */
  each?: number;
  /** Said before the state, for screen readers. */
  label?: string;
  className?: string;
}) {
  const id = useId();
  const { w, h, gap, line, ...rest } = SIZES[size];
  const top = feed ? rest.feed : 1;
  const { slots, low, open, each } = slotsOf(rack, shared);
  const full = isFull(rack);
  const pitch = w + gap;
  const wide = slots.length * pitch - gap;
  const height = top + h + FOOT;
  const words = `${label ? `${label}: ` : ""}${rackWords(rack)}`;
  const slotsReady = slots.flatMap((parts, i) =>
    parts.some((p) => p.state === "ready") ? [i] : [],
  );
  return (
    <svg
      role="img"
      aria-label={words}
      className={cn("rk block shrink-0 overflow-visible", className)}
      width={wide + (bare ? 0 : END)}
      height={height}
      viewBox={`0 0 ${String(wide + (bare ? 0 : END))} ${String(height)}`}
      data-way={way(rack) ?? undefined}
      data-full={full || undefined}
    >
      <title>{each > 1 ? `${words}. Each slot is ${String(each)}` : words}</title>
      <defs>
        <pattern
          id={`${id}h`}
          width={size === "sm" ? 3 : 4}
          height={size === "sm" ? 3 : 4}
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <line y2="4" stroke="var(--ink)" strokeWidth={size === "sm" ? 2 : 2.4} />
        </pattern>
      </defs>
      {feed && slotsReady.length ? (
        <Feed at={slotsReady.map((i) => i * pitch + w / 2)} top={top} size={size} />
      ) : null}
      {slots.map((parts, i) => (
        <g key={i} transform={`translate(${String(i * pitch)} ${String(top)})`}>
          {parts.map((p) => (
            <Slot
              key={p.state}
              state={p.state}
              x={p.from * w}
              w={(p.to - p.from) * w}
              h={h}
              line={line}
              hatch={`url(#${id}h)`}
            />
          ))}
        </g>
      ))}
      {bare ? null : (
        <Bracket low={low} pitch={pitch} gap={gap} wide={wide} y={top + h + 3} open={open} />
      )}
      {bare ? null : full ? (
        <g className="rk-shut" fill="var(--ink)">
          <rect x={wide + 2} y={top - 1} width={1.5} height={h + 5} />
          <rect x={wide + 5} y={top - 1} width={1.5} height={h + 5} />
        </g>
      ) : open ? (
        <g fill="var(--ink-3)">
          {[0, 1, 2].map((n) => (
            <circle key={n} cx={wide + 1 + n * 2.6} cy={top + h / 2} r={0.9} />
          ))}
        </g>
      ) : null}
    </svg>
  );
}

function Slot({
  state,
  x,
  w,
  h,
  line,
  hatch,
}: {
  state: SlotState;
  x: number;
  w: number;
  h: number;
  line: number;
  hatch: string;
}) {
  const half = line / 2;
  const frame = {
    x: x + half,
    y: half,
    width: Math.max(0.5, w - line),
    height: h - line,
    rx: Math.min(1.5, w / 5),
  };
  const box = { x, y: 0, width: w, height: h, rx: Math.min(1.5, w / 5) };
  switch (state) {
    case "ready":
      return <rect {...box} className="rk-ready" fill="var(--ink)" />;
    case "added":
      return (
        <rect
          {...frame}
          className="rk-added"
          fill="var(--ink)"
          fillOpacity={0.32}
          stroke="var(--ink)"
          strokeWidth={line * 0.8}
        />
      );
    case "starting":
      return (
        <>
          <rect {...frame} fill="var(--surface)" stroke="var(--ink)" strokeWidth={line} />
          <rect {...box} className="rk-rise" fill="var(--ink)" />
        </>
      );
    case "draining":
      return (
        <>
          <rect {...frame} fill="var(--surface)" stroke="var(--ink)" strokeWidth={line} />
          <rect {...box} className="rk-fall" fill={hatch} />
        </>
      );
    case "waiting":
      return (
        <rect
          {...frame}
          className="rk-wait"
          fill="none"
          stroke="var(--ink)"
          strokeWidth={line * 1.15}
          strokeDasharray={w < 6 ? "2 1.6" : "3 2.5"}
        />
      );
    case "failed":
      return (
        <g stroke="var(--band-high)" strokeWidth={line * 1.2} fill="none">
          <rect {...frame} />
          <path
            d={`M${String(x + 1)} 1L${String(x + w - 1)} ${String(h - 1)}M${String(x + w - 1)} 1L${String(x + 1)} ${String(h - 1)}`}
          />
        </g>
      );
    default:
      return (
        <rect
          {...frame}
          className="rk-room"
          fill="none"
          stroke="var(--line-strong)"
          strokeWidth={line * 0.8}
        />
      );
  }
}

/** A dimension line under the slots: heavy up to the fewest, thin with an end tick to the most. */
function Bracket({
  low,
  pitch,
  gap,
  wide,
  y,
  open,
}: {
  low: number;
  pitch: number;
  gap: number;
  wide: number;
  y: number;
  open: boolean;
}) {
  const until = low > 0 ? Math.max(1.5, low * pitch - gap) : 0;
  return (
    <g stroke="var(--ink)">
      <path
        d={`M0 ${String(y)}H${String(wide)}${open ? "" : `M${String(wide - 0.4)} ${String(y - 1.5)}v3`}`}
        stroke="var(--line-strong)"
        strokeWidth={0.8}
        fill="none"
      />
      {until > 0 ? <path d={`M0 ${String(y)}H${String(until)}`} strokeWidth={2} /> : null}
    </g>
  );
}

/**
 * The requests on their way in, like a pipe with a tap over each instance that is ready. The pipe
 * gets thinner with each tap, and every tap is as wide as its share, so when an instance joins
 * or leaves all the others change at once.
 */
function Feed({ at, top, size }: { at: number[]; top: number; size: RackSize }) {
  const thick = size === "lg" ? 10 : 5;
  const each = thick / at.length;
  const last = at.at(-1) ?? 0;
  const from = -4;
  let path = `M${String(from)} 0`;
  path += `H${(last + each / 2).toFixed(2)}`;
  // Back along the lower edge, a step deeper after each tap that is still to come.
  for (let i = at.length - 1; i >= 0; i -= 1) {
    const x = at[i] ?? 0;
    const under = (at.length - i - 1) * each;
    path += `V${(top - 2).toFixed(2)}H${(x - each / 2).toFixed(2)}V${(under + each).toFixed(2)}`;
    const before = at[i - 1];
    if (before !== undefined) path += `H${(before + each / 2).toFixed(2)}`;
  }
  path += `H${String(from)}Z`;
  return (
    <g className="rk-feed" aria-hidden>
      <path d={path} fill="var(--ink)" fillOpacity={0.28} />
    </g>
  );
}

/** The count of a rack beside it: "5", and "12 max" once nothing more can come. */
export function RackCount({ rack, className }: { rack: RackState; className?: string }) {
  if (rack.ready === null)
    return (
      <span className={cn("type-figure whitespace-nowrap text-ink-2", className)}>
        {rack.high === null ? `${countText(rack.low)}+` : `max ${countText(rack.high)}`}
      </span>
    );
  return (
    <span className={cn("type-figure font-semibold whitespace-nowrap text-ink", className)}>
      {countText(rack.ready)}
      {rack.added ? (
        <small className="ml-0.5 font-semibold">+{countText(rack.added)}</small>
      ) : isFull(rack) ? (
        <small className="ml-0.5 font-semibold">max</small>
      ) : null}
    </span>
  );
}

/** What happens right now: a solid tag that points up when it grows, an open one down. */
export function ChangeTag({ rack, className }: { rack: RackState; className?: string }) {
  const to = way(rack);
  const e = rack.change;
  return to && e ? <Tag to={to} text={changeText(e)} className={className} /> : null;
}

/** The tag itself: which way, and by how many. */
export function Tag({
  to,
  text,
  className,
}: {
  to: "up" | "down";
  text: string;
  className?: string;
}) {
  return (
    <span className={cn("rk-tag", to, className)} aria-hidden>
      <svg width="8" height="8" viewBox="0 0 8 8">
        <path
          d={to === "up" ? "M4 1L7.4 6.6H.6Z" : "M4 7L.6 1.4H7.4Z"}
          fill={to === "up" ? "currentColor" : "none"}
          stroke="currentColor"
          strokeWidth="1.1"
          strokeLinejoin="round"
        />
      </svg>
      {text}
    </span>
  );
}
