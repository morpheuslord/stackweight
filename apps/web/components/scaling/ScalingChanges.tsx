import { ArrowRight } from "lucide-react";
import type { Scales, ScalingChange } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { money } from "@/lib/format";
import { atRest, boundsText, comparedOf, countText, sharedEach } from "@/lib/scaling";
import { Rack } from "./Rack";

/** What a change can add at the peak: "up to $283 more a month at its most". */
export function peakText(usd: ScalingChange["usd_at_most"]): string {
  const n = usd === null || usd === undefined ? 0 : Number(usd);
  if (!n) return "";
  return `up to ${money(Math.abs(n))} ${n > 0 ? "more" : "less"} a month at its most`;
}

/** The racks of one part side by side, read against each other. */
export function RackPair({
  before,
  after,
  label,
  className,
}: {
  before: Scales | null;
  after: Scales | null;
  label: string;
  className?: string;
}) {
  const c = comparedOf(before, after);
  const side = (rack: typeof c.before, when: string) =>
    rack ? (
      <Rack rack={rack} each={c.each} label={`${label} ${when}`} />
    ) : (
      <span className="text-caption text-ink-3">doesn&apos;t scale</span>
    );
  return (
    <span className={cn("inline-flex flex-wrap items-center gap-2.5", className)}>
      {side(c.before, "before")}
      <ArrowRight aria-hidden size={13} className="shrink-0 text-ink-3" />
      {side(c.after, "after")}
    </span>
  );
}

/** What scales differently between two versions, one row for each part. */
export function ScalingChanges({
  changes,
  bare = false,
}: {
  changes: readonly ScalingChange[] | undefined;
  /** Only the rows, inside another box. */
  bare?: boolean;
}) {
  if (!changes?.length) return null;
  const rows = (
    <ul className="rk-changes">
      {changes.map((c) => (
        <li key={`${c.address} ${c.after?.unit ?? c.before?.unit ?? ""}`}>
          <span className="min-w-0">
            <b className="font-semibold">{c.label}</b>
            <span className="block text-caption break-words text-ink-2">{c.text}</span>
          </span>
          <RackPair before={c.before ?? null} after={c.after ?? null} label={c.label} />
          <span className="text-caption text-ink-2 sm:text-right">{peakText(c.usd_at_most)}</span>
        </li>
      ))}
    </ul>
  );
  if (bare) return rows;
  return (
    <section className="sheet" aria-labelledby="scaling-changes">
      <div className="hx-tools">
        <h2 id="scaling-changes" className="font-semibold">
          What scales differently
        </h2>
        <span className="text-caption text-ink-3">
          The slots are the most there can be, the heavy line the fewest
        </span>
      </div>
      {rows}
    </section>
  );
}

/** The rack of each part of a deployment, with its name and bounds. */
export function RackList({
  scales,
  labels,
  most = 6,
}: {
  scales: readonly Scales[];
  labels: (address: string) => string;
  most?: number;
}) {
  if (!scales.length) return null;
  const shown = scales.slice(0, most);
  const rest = scales.length - shown.length;
  return (
    <ul className="rk-list" aria-label="What scales here">
      {shown.map((s) => {
        const rack = atRest(s);
        const name = labels(s.address);
        return (
          <li
            key={`${s.address} ${s.unit}`}
            title={s.triggers.map((t) => t.text).join("; ") || s.by}
          >
            <Rack rack={rack} each={sharedEach([rack])} label={name} />
            <span>
              {name} <span className="text-ink-3">{`${boundsText(rack)} ${s.unit}`}</span>
            </span>
          </li>
        );
      })}
      {rest > 0 ? <li className="text-ink-3">and {countText(rest)} more</li> : null}
    </ul>
  );
}
