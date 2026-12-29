import { RackLegend } from "@/components/scaling/RackLegend";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { ReachMark } from "@/components/ui/ReachMark";
import { REACH_WORD } from "@/lib/access";
import type { ReachLevel } from "@/lib/api/types";
import { count, money } from "@/lib/format";
import type { Band, LensId } from "@/lib/lenses/types";

/** The reach marks the legend explains; the others follow from their words. */
const REACH_KEY: ReachLevel[] = ["internet", "cloudflare", "network", "closed"];

const BAND_WORDS: Record<Band, string> = { low: "under 60%", mid: "60 to 90%", high: "over 90%" };

/** What the marks on the canvas mean for the active lenses, in the canvas's own foot. */
export function Legend({
  active,
  actions,
  total,
  peakFactor,
  scaling = null,
}: {
  active: LensId[];
  actions: string[];
  /** The monthly total the cost share bars are a share of. */
  total?: number;
  peakFactor?: number;
  /** Something on the canvas scales; `now` while one moment of a played load is shown. */
  scaling?: { now: boolean } | null;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11.5px] text-ink-2">
      {active.includes("load")
        ? (["low", "mid", "high"] as Band[]).map((b) => (
            <span key={b} className="inline-flex items-center gap-1.5">
              <BandSwatch band={b} className="size-[11px]" />
              {BAND_WORDS[b]}
            </span>
          ))
        : null}
      {active.includes("load") ? (
        <span className="text-ink-3">
          · {scaling?.now ? "at this moment" : "at peak"}
          {!scaling?.now && peakFactor && peakFactor !== 1 ? `, ×${count(peakFactor)}` : ""}
        </span>
      ) : null}
      {active.includes("cost") ? (
        <>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="inline-block h-[3px] w-6 bg-ink" />
            share of {money(total)}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block h-2.5 w-3.5 rounded-[2px] border border-dashed border-warn"
            />
            not fully priced
          </span>
          <span className="inline-flex items-center gap-1.5">
            <svg width="24" height="6" aria-hidden>
              <path d="M0,3H24" stroke="var(--warn)" strokeWidth="1.5" strokeDasharray="4 3" />
            </svg>
            billable transfer
          </span>
        </>
      ) : null}
      {active.includes("bottlenecks") ? (
        <>
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="grid size-4 place-items-center rounded-full bg-ink text-[9.5px] font-semibold text-paper"
            >
              1
            </span>
            breaks first
          </span>
          <span className="text-ink-3">others fade</span>
        </>
      ) : null}
      {active.includes("access") ? (
        <>
          {REACH_KEY.map((level) => (
            <span key={level} className="inline-flex items-center gap-1.5">
              <ReachMark level={level} />
              {level === "cloudflare" ? "only an edge network" : REACH_WORD[level]}
            </span>
          ))}
          <span className="inline-flex items-center gap-1.5">
            <svg width="24" height="6" aria-hidden>
              <path d="M0,3H24" stroke="var(--band-high)" strokeWidth="2" strokeDasharray="4 3" />
            </svg>
            blocked by the rules
          </span>
        </>
      ) : null}
      {active.includes("security") ? (
        <>
          {(["internet", "closed"] as ReachLevel[]).map((level) => (
            <span key={level} className="inline-flex items-center gap-1.5">
              <ReachMark level={level} />
              {level === "internet" ? "open now" : "closed now"}
            </span>
          ))}
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block h-2.5 w-3.5 rounded-[2px] border border-error"
            />
            fix it
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block h-2.5 w-3.5 rounded-[2px] border border-warn"
            />
            look at it
          </span>
        </>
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
      {scaling ? <RackLegend moving={scaling.now} /> : null}
    </div>
  );
}
