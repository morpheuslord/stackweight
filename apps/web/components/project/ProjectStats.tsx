import { BandSwatch } from "@/components/ui/BandSwatch";
import { RangeRule } from "@/components/ui/RangeRule";
import { Readout } from "@/components/ui/Readout";
import type { Project } from "@/lib/api/types";
import { money, percent, costTotal } from "@/lib/format";

/** The baseline at a glance: four readouts in one strip, split by hairlines. */
export function ProjectStats({ baseline }: { baseline: NonNullable<Project["baseline"]> }) {
  return (
    <section
      aria-label="Baseline"
      className="grid grid-cols-2 gap-px overflow-hidden rounded-panel border border-line bg-line lg:grid-cols-4"
    >
      <div className="bg-surface px-5 py-4">
        <Readout
          label="Monthly estimate, baseline"
          value={costTotal(baseline.monthly, baseline.unpriced).text}
        />
        {costTotal(baseline.monthly, baseline.unpriced).note ? (
          <span className="block text-micro font-medium text-band-mid">
            {costTotal(baseline.monthly, baseline.unpriced).note}
          </span>
        ) : null}
        <RangeRule
          low={baseline.range.low}
          expected={baseline.monthly}
          high={baseline.range.high}
          className="block max-w-[200px]"
        />
      </div>
      <div className="bg-surface px-5 py-4">
        <Readout
          label="Coverage"
          value={percent(baseline.coverage)}
          detail={`${String(baseline.unpriced)} unpriced, ${String(baseline.assumed)} assumed`}
        />
      </div>
      <div className="bg-surface px-5 py-4">
        {baseline.first_bottleneck ? (
          <Readout
            label="First bottleneck"
            tone="high"
            value={
              <span className="flex items-center gap-2">
                <BandSwatch band="high" className="size-4" />
                {baseline.first_bottleneck.label}
              </span>
            }
            detail={baseline.first_bottleneck.detail}
          />
        ) : (
          <Readout label="First bottleneck" value="None" detail="Nothing passes 90% at this load" />
        )}
      </div>
      <div className="bg-surface px-5 py-4">
        <Readout
          label="Hidden costs"
          value={money(baseline.hidden_monthly)}
          detail={`${percent(baseline.hidden_monthly / baseline.monthly)} of the monthly total`}
        />
      </div>
    </section>
  );
}
