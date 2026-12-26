import { Ring } from "@/components/ui/Ring";
import type { Coverage, PricingState } from "@/lib/api/types";
import { count, percent } from "@/lib/format";
import { leftOutNames, plural } from "@/lib/summary/text";

const STATES: { key: PricingState; label: string; mark: string }[] = [
  { key: "priced", label: "Priced", mark: "bg-band-low" },
  { key: "priced_with_assumptions", label: "Priced on an assumption", mark: "bg-band-mid" },
  { key: "free", label: "Known free", mark: "bg-surface-3 border border-line-strong" },
  { key: "excluded", label: "Excluded", mark: "bg-paper border border-dashed border-line-strong" },
  { key: "unpriced", label: "Unpriced", mark: "bg-band-high" },
];

/** Coverage score with the count of resources in each pricing state. */
export function CoverageScore({ coverage }: { coverage: Coverage }) {
  return (
    <section aria-labelledby="coverage-score-title" className="flex flex-wrap items-center gap-6">
      <div className="flex items-center gap-3">
        <Ring value={coverage.score} size={64} label={`Coverage ${percent(coverage.score)}`} />
        <div>
          <h3 id="coverage-score-title" className="type-heading text-h2">
            Coverage {percent(coverage.score)}
          </h3>
          <p className="text-caption text-ink-3">
            {count(coverage.total - coverage.excluded)} resources counted,{" "}
            {count(coverage.excluded)} excluded
          </p>
          {coverage.charges_without_price > 0 ? (
            <p className="text-caption text-ink-2">
              {plural(coverage.charges_without_price, "charge")} on{" "}
              {plural(coverage.partly_priced, "priced resource")} without a price, not in the total
            </p>
          ) : null}
          {coverage.left_out.length > 0 ? (
            <p className="text-caption text-ink-2">Left out: {leftOutNames(coverage.left_out)}</p>
          ) : null}
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 sm:grid-cols-3">
        {STATES.map((s) => (
          <div key={s.key} className="flex items-center gap-2">
            <span aria-hidden className={`inline-block size-2.5 rounded-sm ${s.mark}`} />
            <dt className="text-caption text-ink-2">{s.label}</dt>
            <dd className="type-figure text-caption font-medium text-ink">
              {count(coverage[s.key])}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
