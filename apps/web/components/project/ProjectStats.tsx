import Link from "next/link";
import { Badge } from "@/components/ui/Badge";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Meter } from "@/components/ui/Meter";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import { bottleneckBand } from "@/components/projects/ProjectTable";
import type { Project } from "@/lib/api/types";
import { costTotal, money, percent } from "@/lib/format";

const HIDDEN_KINDS = "NAT processing, cross-zone transfer, log ingestion, public IPv4";

/**
 * The hidden-cost readout: the total, then each rule found with its monthly amount. A rule
 * with nothing priced reads "unknown", one with some items unpriced reads "at least".
 */
export function HiddenCosts({ baseline }: { baseline: NonNullable<Project["baseline"]> }) {
  const items = baseline.hidden_items ?? [];
  const unknown = items.filter((h) => h.monthly === null || h.partial).length;
  const total = costTotal(baseline.hidden_monthly, items.length ? unknown : 0);
  const more = (baseline.hidden_count ?? items.length) - items.length;
  return (
    <div className="border-t border-line px-6 py-5 sm:border-t-0 lg:border-r">
      <p className="readout-k">Hidden costs</p>
      <p className="readout-v mt-1">
        {total.text}
        {total.text !== "Unknown" ? <small>/mo</small> : null}
      </p>
      {total.note ? (
        <Badge tone="mid" dashed className="mt-1">
          {total.note}
        </Badge>
      ) : null}
      {items.length ? (
        <>
          <p className="sr-only">
            {baseline.hidden_count ?? items.length} hidden{" "}
            {(baseline.hidden_count ?? items.length) === 1 ? "cost" : "costs"} found
          </p>
          <ul aria-label="Hidden costs found" className="mt-3 space-y-1.5">
            {items.map((h) => (
              <li key={h.rule_id} className="flex items-baseline gap-3 text-control">
                <span className="min-w-0 flex-1 truncate text-ink-2" title={h.rule_id}>
                  {h.title}
                </span>
                {h.monthly === null ? (
                  <span className="text-caption text-ink-3">unknown</span>
                ) : (
                  <span className="fig text-ink">
                    {h.partial ? <span className="text-caption text-ink-3">at least </span> : null}
                    {money(h.monthly)}
                  </span>
                )}
              </li>
            ))}
          </ul>
          {more > 0 ? (
            <p className="mt-1.5 text-caption text-ink-3">
              and {more} more {more === 1 ? "charge" : "charges"}
            </p>
          ) : null}
        </>
      ) : baseline.hidden_count === 0 ? (
        <p className="mt-2 text-caption text-ink-3">
          No charges outside the code were found, such as {HIDDEN_KINDS}.
        </p>
      ) : (
        <p className="mt-2 text-caption text-ink-3">
          {baseline.monthly > 0 && baseline.hidden_monthly > 0
            ? `${percent(baseline.hidden_monthly / baseline.monthly)} of the monthly total, from charges the code does not name: ${HIDDEN_KINDS}.`
            : `Charges the code does not name: ${HIDDEN_KINDS}.`}
        </p>
      )}
    </div>
  );
}

/** The baseline at a glance: four readouts on one sheet, split by hairlines. */
export function ProjectStats({
  baseline,
  coverageHref,
  pricesNote,
}: {
  baseline: NonNullable<Project["baseline"]>;
  coverageHref?: string;
  /** Shown while a provider's first price download is still running. */
  pricesNote?: string | null;
}) {
  const total = costTotal(baseline.monthly, baseline.unpriced);
  const fb = baseline.first_bottleneck;
  const band = fb ? bottleneckBand(fb.util) : null;
  // A range says something only when there is a total and usage moves it.
  const ranged =
    total.text !== "Unknown" && money(baseline.range.low) !== money(baseline.range.high);
  return (
    <section
      aria-label="Baseline"
      data-settle
      className="sheet grid grid-cols-1 overflow-hidden sm:grid-cols-2 lg:grid-cols-[1.5fr_1fr_1fr_1.25fr]"
    >
      <div className="px-6 py-5 lg:border-r lg:border-line">
        <p className="readout-k">Monthly estimate, baseline</p>
        <p className="readout-v mt-1 text-hero">
          {total.text}
          {total.text !== "Unknown" ? <small>/mo</small> : null}
        </p>
        {total.note ? (
          <p className="mt-1 flex flex-wrap items-center gap-2">
            <Badge tone="mid" dashed>
              {total.note}
            </Badge>
            {coverageHref ? (
              <Link href={coverageHref} className="link text-caption">
                See why
                <span className="sr-only">
                  {" "}
                  {baseline.unpriced === 1
                    ? "1 item is"
                    : `${String(baseline.unpriced)} items are`}{" "}
                  not priced
                </span>
              </Link>
            ) : null}
          </p>
        ) : null}
        {pricesNote && baseline.unpriced > 0 ? (
          <p role="status" className="mt-2 max-w-[370px] text-caption text-ink-2">
            {pricesNote}
          </p>
        ) : null}
        {ranged ? (
          <>
            <RangeRule
              low={baseline.range.low}
              expected={baseline.monthly}
              high={baseline.range.high}
              bare
              className="mt-4 max-w-[370px]"
            />
            <p className="rr-labels max-w-[370px]">
              <span>{money(baseline.range.low)} if usage runs low</span>
              <span>{money(baseline.range.high)} at the high estimate</span>
            </p>
          </>
        ) : null}
      </div>
      <HiddenCosts baseline={baseline} />
      <div className="border-t border-line px-6 py-5 lg:border-t-0 lg:border-r">
        <p className="readout-k">Coverage</p>
        <div className="mt-1 flex items-center gap-3">
          <Ring
            value={baseline.coverage}
            size={40}
            showValue={false}
            label={`Coverage ${percent(baseline.coverage)}`}
          />
          <p className="readout-v text-hero">{percent(baseline.coverage)}</p>
        </div>
        <div className="mt-3 flex flex-wrap gap-1.5">
          {baseline.unpriced ? <Badge tone="mid">{baseline.unpriced} unpriced</Badge> : null}
          {baseline.assumed ? <Badge>{baseline.assumed} assumed</Badge> : null}
        </div>
        {coverageHref && baseline.unpriced + baseline.assumed > 0 ? (
          <Link href={coverageHref} className="link mt-2 inline-block text-caption">
            See what to fill in
          </Link>
        ) : null}
      </div>
      <div className="border-t border-line px-6 py-5 lg:border-t-0">
        <p className="readout-k">First bottleneck</p>
        {fb && band ? (
          <>
            <p className="mt-1 flex items-center gap-2.5 text-h2 font-semibold">
              <BandSwatch band={band} className="size-4" />
              {fb.label}
            </p>
            {fb.util !== null && fb.util !== undefined ? (
              <Meter
                value={fb.util}
                band={band}
                label={percent(fb.util)}
                name={`${fb.label} at peak`}
                className="mt-3"
              />
            ) : null}
            <p className="mt-3 text-caption text-ink-3">{fb.detail}</p>
          </>
        ) : (
          <>
            <p className="readout-v mt-1">Not known</p>
            <p className="mt-1 text-caption text-ink-3">
              The load reaches no part with a known limit yet. Describe the load under Definitions.
            </p>
          </>
        )}
      </div>
    </section>
  );
}
