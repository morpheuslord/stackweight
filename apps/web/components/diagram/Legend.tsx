import { BandSwatch } from "@/components/ui/BandSwatch";
import { BAND_LABEL } from "@/lib/lenses/bands";
import type { Band, LensId } from "@/lib/lenses/types";

/** What the marks mean for the active lenses. Bands show their hatch next to the words. */
export function Legend({ active, actions }: { active: LensId[]; actions: string[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-caption text-ink-2">
      {active.includes("load") ? <span>Line width: operations per second</span> : null}
      {active.includes("load") || active.includes("bottlenecks")
        ? (["low", "mid", "high"] as Band[]).map((b) => (
            <span key={b} className="inline-flex items-center gap-1.5">
              <BandSwatch band={b} />
              {BAND_LABEL[b]}
            </span>
          ))
        : null}
      {active.includes("cost") ? (
        <span className="inline-flex items-center gap-1.5">
          <svg width="22" height="6" aria-hidden>
            <line
              x1="0"
              y1="3"
              x2="22"
              y2="3"
              stroke="var(--src-hidden)"
              strokeWidth="2"
              strokeDasharray="5 3"
            />
          </svg>
          Billable path, dashed when it crosses zones
        </span>
      ) : null}
      {active.includes("bottlenecks") ? (
        <span>Outlined and numbered: over 90%. Faded: under 60% and off the feeding paths</span>
      ) : null}
      {active.includes("division")
        ? actions.map((a, i) => (
            <span key={a} className="inline-flex items-center gap-1.5">
              <span
                aria-hidden
                className="inline-block h-1 w-4 rounded"
                style={{ background: `var(--series-${String((i % 6) + 1)})` }}
              />
              {a}
            </span>
          ))
        : null}
      <span className="inline-flex items-center gap-1.5">
        <svg width="18" height="12" aria-hidden>
          <rect
            x="1"
            y="1"
            width="16"
            height="10"
            rx="5"
            fill="none"
            stroke="var(--src-variable)"
            strokeDasharray="3 2"
          />
        </svg>
        Security group
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span
          aria-hidden
          className="inline-block h-3 w-4 rounded-[3px] border border-dashed border-line-strong"
        />
        Derived node
      </span>
    </div>
  );
}
