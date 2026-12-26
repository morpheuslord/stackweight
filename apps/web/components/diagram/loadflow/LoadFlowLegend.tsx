"use client";

import { useRef, type KeyboardEvent } from "react";
import { RackLegend } from "@/components/scaling/RackLegend";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { cn } from "@/lib/cn";
import { count } from "@/lib/format";
import type { Band } from "@/lib/lenses/types";

const BAND_WORDS: Record<Band, string> = { low: "under 60%", mid: "60 to 90%", high: "over 90%" };

export const LOAD_FLOW_EXPLAINER =
  "Traffic enters on the left, moves through the services your load definition names, and ends at storage or outside. Thicker lines carry more requests.";

/** What the load flow's marks mean, in the canvas's foot. */
export function LoadFlowLegend({
  peakFactor,
  scales = false,
  now = false,
}: {
  peakFactor: number;
  /** Something on the canvas scales. */
  scales?: boolean;
  /** The canvas shows one moment of it. */
  now?: boolean;
}) {
  return (
    <div className="flex flex-col gap-1 text-[11.5px] text-ink-2">
      {now ? null : <p className="text-ink">{LOAD_FLOW_EXPLAINER}</p>}
      <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
        <span className="inline-flex items-center gap-1.5">
          <svg width="34" height="14" aria-hidden>
            <path d="M0,3H34" stroke="var(--ink)" strokeOpacity="0.35" strokeWidth="1.5" />
            <path d="M0,10H34" stroke="var(--ink)" strokeOpacity="0.35" strokeWidth="7" />
          </svg>
          requests per second
        </span>
        <span className="inline-flex items-center gap-1.5">
          <svg width="24" height="6" aria-hidden>
            <path d="M0,3H24" stroke="var(--ink-3)" strokeWidth="1.25" strokeDasharray="4 3" />
          </svg>
          data only
        </span>
        {(["low", "mid", "high"] as Band[]).map((b) => (
          <span key={b} className="inline-flex items-center gap-1.5">
            <BandSwatch band={b} className="size-[11px]" />
            {BAND_WORDS[b]}
          </span>
        ))}
        <span className="text-ink-3">
          {now
            ? "utilisation and rates of this moment"
            : `utilisation at peak${peakFactor !== 1 ? ` (×${count(peakFactor)})` : ""}, rates average`}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span
            aria-hidden
            className="flex h-4 items-center rounded-full bg-ink px-1.5 text-[9.5px] font-semibold text-paper"
          >
            1 full first
          </span>
          top bottlenecks
        </span>
        {scales ? <RackLegend moving={now} /> : null}
      </div>
    </div>
  );
}

/**
 * Which driver's path to draw alone: "All traffic" or one driver. A radio group (arrow keys
 * move the choice), so tracing works without a pointer. On a phone the names wrap: beside each
 * other they are wider than the screen.
 */
export function TraceSwitch({
  drivers,
  traced,
  onTrace,
}: {
  drivers: string[];
  traced: string | null;
  onTrace: (driver: string | null) => void;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const options: (string | null)[] = [null, ...drivers];
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step =
      e.key === "ArrowRight" || e.key === "ArrowDown"
        ? 1
        : e.key === "ArrowLeft" || e.key === "ArrowUp"
          ? -1
          : 0;
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    const i = options.indexOf(traced);
    const next = (i + step + options.length) % options.length;
    onTrace(options[next] ?? null);
    refs.current[next]?.focus();
  };
  if (!drivers.length) return null;
  return (
    <div className="flex items-center gap-2 text-[12px] max-sm:items-start">
      <span id="lf-trace-label" className="text-ink-2 max-sm:mt-[7px]">
        Trace
      </span>
      <div
        role="radiogroup"
        aria-labelledby="lf-trace-label"
        onKeyDown={onKeyDown}
        className="seg sm min-w-0 bg-surface shadow-[var(--shadow-1)] max-sm:max-h-[86px] max-sm:flex-wrap max-sm:overflow-y-auto"
      >
        {options.map((d, i) => (
          <button
            key={d ?? "all"}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={traced === d}
            data-state={traced === d ? "active" : undefined}
            tabIndex={traced === d ? 0 : -1}
            onClick={() => {
              onTrace(d);
            }}
            className={cn("max-w-full min-w-0", d && "font-mono")}
          >
            <span className="truncate">{d ?? "All traffic"}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
