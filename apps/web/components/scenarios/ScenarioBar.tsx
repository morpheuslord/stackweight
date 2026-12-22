"use client";

import { BandSwatch } from "@/components/ui/BandSwatch";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import type { Bottleneck, Evaluation, GraphView, Scenario } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { costTotal, count, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";
import { CompareToggle } from "./CompareToggle";

interface ScenarioBarProps {
  scenarios: Scenario[];
  scenarioId: string;
  onScenario: (id: string) => void;
  compareWith: string | null;
  onCompare: (id: string | null) => void;
  evaluation: Evaluation | undefined;
  view: GraphView | undefined;
  pending: boolean;
  dirty: boolean;
  canSave: boolean;
  unknownCount: number;
  onOpenCoverage: () => void;
  onSaveAs: () => void;
  onReset: () => void;
  /** The open scenario is the scan's baseline, which is never changed in place. */
  isBaseline?: boolean;
  /** A save, create or delete is running. */
  busy?: boolean;
  exporting?: boolean;
  onSave?: () => void;
  onDelete?: () => void;
  onExport?: (format: "csv" | "json") => void;
}

/** When the first bottleneck saturates, in driver terms when known, else as a scale. */
function saturation(b: Bottleneck): string {
  if (b.saturation_driver_value !== null)
    return `saturates at ${count(b.saturation_driver_value)} users`;
  if (b.saturation_scale !== null)
    return `saturates at ${String(Math.round(b.saturation_scale * 100) / 100)}× today's load`;
  return "does not saturate in the sweep";
}

/** Scenario selection, compare, and the three readouts: total with range, coverage, first bottleneck. */
export function ScenarioBar(p: ScenarioBarProps) {
  const est = p.evaluation?.estimate;
  const total = est ? costTotal(est.total_monthly, est.coverage.unpriced) : null;
  const first = p.evaluation?.load.bottlenecks[0];
  const firstLabel = first
    ? (p.view?.resources.find((r) => r.address === first.address)?.label ?? first.address)
    : null;
  return (
    <div className="flex flex-wrap items-stretch gap-x-6 gap-y-3 border-b border-line bg-surface px-4 py-2.5">
      <div className="flex items-end gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="scenario" className="text-caption text-ink-3">
            Scenario
          </label>
          <Select
            id="scenario"
            value={p.scenarioId}
            onChange={(e) => {
              p.onScenario(e.target.value);
            }}
            className="w-[220px]"
          >
            {p.scenarios.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
        </div>
        <CompareToggle
          scenarios={p.scenarios.filter((s) => s.id !== p.scenarioId)}
          value={p.compareWith}
          onChange={p.onCompare}
        />
      </div>
      <div
        className={cn("flex items-stretch gap-6 transition-opacity", p.pending && "opacity-70")}
        aria-busy={p.pending}
      >
        <div className="border-l border-line pl-6">
          <span className="text-caption text-ink-3">Monthly</span>
          <span className="type-figure block text-h1" data-testid="monthly-total">
            {total ? total.text : "…"}
          </span>
          {total?.note ? (
            <span className="block text-micro font-medium text-band-mid" data-testid="monthly-note">
              {total.note}
            </span>
          ) : null}
          {est && total?.text !== "Unknown" ? (
            <RangeRule
              low={est.range.low}
              expected={est.total_monthly}
              high={est.range.high}
              className="block w-[140px]"
            />
          ) : null}
        </div>
        <button
          type="button"
          onClick={p.onOpenCoverage}
          className="flex items-center gap-2.5 rounded-control border-l border-line pr-2 pl-6 text-left hover:bg-surface-2"
        >
          {est ? (
            <Ring
              value={est.coverage.score}
              size={42}
              label={`Coverage ${percent(est.coverage.score)}`}
            />
          ) : null}
          <span>
            <span className="block text-caption text-ink-3">Coverage</span>
            <span className="block text-caption font-medium text-accent underline underline-offset-4">
              {p.unknownCount} {p.unknownCount === 1 ? "item" : "items"} to review
            </span>
          </span>
        </button>
        <div className="border-l border-line pl-6">
          <span className="text-caption text-ink-3">First bottleneck</span>
          {first && firstLabel ? (
            <>
              <span
                className={cn(
                  "type-figure flex items-center gap-1.5 text-h3",
                  first.utilisation === null || first.utilisation > 0.9
                    ? "text-band-high"
                    : "text-ink",
                )}
              >
                <BandSwatch
                  band={first.utilisation === null ? "high" : bandOf(first.utilisation)}
                />
                {firstLabel} {first.dimension},{" "}
                {first.utilisation === null ? "unbounded" : percent(first.utilisation)}
              </span>
              <span className="text-caption text-ink-2">{saturation(first)}</span>
            </>
          ) : (
            <span className="block text-caption text-ink-2">None assessable</span>
          )}
        </div>
      </div>
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <span role="status" className="text-caption text-ink-3">
          {p.pending ? "Updating" : ""}
        </span>
        {p.dirty ? (
          <Button size="sm" variant="ghost" onClick={p.onReset}>
            Discard changes
          </Button>
        ) : null}
        {p.canSave && p.dirty && !p.isBaseline && p.onSave ? (
          <Button size="sm" variant="primary" onClick={p.onSave} pending={p.busy}>
            Save changes
          </Button>
        ) : null}
        {p.canSave ? (
          <Button
            size="sm"
            variant={p.dirty && p.isBaseline !== false ? "primary" : "secondary"}
            onClick={p.onSaveAs}
            pending={p.busy}
          >
            Save as scenario
          </Button>
        ) : null}
        {p.onExport ? (
          <>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => p.onExport?.("csv")}
              pending={p.exporting}
              title="Line items of the saved scenario as CSV"
            >
              Export CSV
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => p.onExport?.("json")}
              pending={p.exporting}
              title="The saved scenario and its evaluation as JSON"
            >
              Export JSON
            </Button>
          </>
        ) : null}
        {p.canSave && !p.isBaseline && p.onDelete ? (
          <Button size="sm" variant="danger" onClick={p.onDelete} pending={p.busy}>
            Delete scenario
          </Button>
        ) : null}
      </div>
    </div>
  );
}
