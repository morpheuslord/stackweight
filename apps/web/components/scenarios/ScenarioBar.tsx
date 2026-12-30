"use client";

import { ArrowUpDown, Download, MoreHorizontal, Pencil, Save, Trash2 } from "lucide-react";
import type { ReactNode } from "react";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import {
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuTrigger,
} from "@/components/ui/Menu";
import { RangeRule } from "@/components/ui/RangeRule";
import { Ring } from "@/components/ui/Ring";
import type { Bottleneck, Evaluation, GraphView, Scenario } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { withoutPrice } from "@/lib/coverage";
import { dimensionName } from "@/lib/dimensions";
import { costTotal, count, inCurrency, percent } from "@/lib/format";
import { bandOf } from "@/lib/lenses/bands";
import { percentDone, type CalcProgress } from "@/lib/progress";

interface ScenarioBarProps {
  scenarios: Scenario[];
  scenarioId: string;
  onScenario: (id: string) => void;
  compareWith: string | null;
  onCompare: (id: string | null) => void;
  evaluation: Evaluation | undefined;
  view: GraphView | undefined;
  pending: boolean;
  /** The running evaluation's progress: the line under the row fills as it goes. */
  progress?: CalcProgress | null;
  dirty: boolean;
  canSave: boolean;
  unknownCount: number;
  onOpenCoverage: () => void;
  onSaveAs: () => void;
  onReset: () => void;
  /** The view switch (lenses), shown beside the scenario. */
  lenses?: ReactNode;
  /** The open scenario is the scan's baseline, which is never changed in place. */
  isBaseline?: boolean;
  /** A save, create or delete is running. */
  busy?: boolean;
  exporting?: boolean;
  onSave?: () => void;
  onDelete?: () => void;
  onRename?: () => void;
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

/**
 * The workspace's instrument row: scenario and view on the left; the monthly total with its
 * range, coverage and the first bottleneck in the middle; compare and save on the right.
 */
export function ScenarioBar(p: ScenarioBarProps) {
  const est = p.evaluation?.estimate;
  const total = est ? costTotal(est.total_monthly, withoutPrice(est.coverage)) : null;
  const first = p.evaluation?.load.bottlenecks[0];
  const firstLabel = first
    ? (p.view?.resources.find((r) => r.address === first.address)?.label ?? first.address)
    : null;
  const band = first ? (first.utilisation === null ? "high" : bandOf(first.utilisation)) : null;
  const others = p.scenarios.filter((s) => s.id !== p.scenarioId);
  const current = p.scenarios.find((s) => s.id === p.scenarioId);
  return (
    <div
      className="relative flex flex-wrap items-center gap-x-3.5 gap-y-3 border-b border-line bg-surface px-5 py-3 2xl:gap-x-4"
      aria-busy={p.pending}
    >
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
          className="w-[170px]"
        >
          {p.scenarios.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
              {p.dirty && s.id === p.scenarioId ? " (edited)" : ""}
            </option>
          ))}
        </Select>
      </div>
      {p.lenses ? (
        <div className="flex flex-col gap-1">
          <span className="text-caption text-ink-3">View</span>
          {p.lenses}
        </div>
      ) : null}
      <span className="flex-1 max-sm:hidden" />
      <div className="flex items-end gap-3">
        <div>
          <span className="readout-k">Monthly, expected</span>
          <span className="readout-v block text-[28px]" data-testid="monthly-total">
            {total ? total.text : "…"}
            {total && total.text !== "Unknown" ? <small>/mo</small> : null}
          </span>
          {est?.display && total?.text !== "Unknown" ? (
            <span
              className="block text-caption text-ink-2"
              data-testid="monthly-display"
              title={est.display.note}
            >
              {inCurrency(est.display.total, est.display.code)} at {est.display.rate}
            </span>
          ) : null}
          {total?.note ? (
            <span className="badge warn dashed mt-0.5" data-testid="monthly-note">
              {total.note}
            </span>
          ) : null}
        </div>
        {est && total?.text !== "Unknown" ? (
          <RangeRule
            low={est.range.low}
            expected={est.total_monthly}
            high={est.range.high}
            className="mb-0.5 w-[120px] 2xl:w-[140px]"
          />
        ) : null}
      </div>
      <span aria-hidden className="h-10 w-px bg-line max-sm:hidden" />
      <button
        type="button"
        onClick={p.onOpenCoverage}
        className="flex items-center gap-2.5 rounded-control px-1 py-0.5 text-left hover:bg-surface-2"
      >
        {est ? (
          <Ring
            value={est.coverage.score}
            size={30}
            showValue={false}
            label={`Coverage ${percent(est.coverage.score)}`}
          />
        ) : null}
        <span>
          <span className="block text-caption text-ink-3">Coverage</span>
          <span className="fig block text-[17px] leading-tight font-semibold">
            {est ? percent(est.coverage.score) : "…"}
          </span>
          <span className="block text-micro text-ink-3 underline decoration-line-strong underline-offset-2">
            {p.unknownCount === 0
              ? "nothing to review"
              : `${String(p.unknownCount)} ${p.unknownCount === 1 ? "item" : "items"} to review`}
          </span>
        </span>
      </button>
      <span aria-hidden className="h-10 w-px bg-line max-sm:hidden" />
      <div className="max-w-[230px] min-w-[150px]">
        <span className="block text-caption text-ink-3">First bottleneck</span>
        {first && firstLabel && band ? (
          <span className="flex items-center gap-2">
            <BandSwatch band={band} className="size-5" />
            <span className="min-w-0">
              <span className="block text-[14.5px] leading-tight font-semibold">
                {firstLabel} {dimensionName(first.dimension)},{" "}
                <span className={cn("fig", `t-${band}`)}>
                  {first.utilisation === null ? "over its limit" : percent(first.utilisation)}
                </span>
              </span>
              <span className="block text-micro text-ink-3">{saturation(first)}</span>
            </span>
          </span>
        ) : (
          <span className="block text-caption text-ink-2">No limit known</span>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <Menu>
          <MenuTrigger asChild>
            <Button disabled={!others.length} aria-pressed={p.compareWith !== null}>
              <ArrowUpDown aria-hidden size={14} />
              {p.compareWith ? "Comparing" : "Compare"}
            </Button>
          </MenuTrigger>
          <MenuContent align="end" className="w-64">
            <MenuLabel>compare {current?.name ?? "this scenario"} with</MenuLabel>
            <MenuRadioGroup
              value={p.compareWith ?? ""}
              onValueChange={(id) => {
                p.onCompare(id);
              }}
            >
              {others.map((s) => (
                <MenuRadioItem key={s.id} value={s.id}>
                  {s.name}
                </MenuRadioItem>
              ))}
            </MenuRadioGroup>
            {p.compareWith ? (
              <>
                <MenuSeparator />
                <MenuItem
                  onSelect={() => {
                    p.onCompare(null);
                  }}
                >
                  Stop comparing
                </MenuItem>
              </>
            ) : null}
          </MenuContent>
        </Menu>
        {p.dirty ? (
          <Button variant="ghost" onClick={p.onReset}>
            Discard changes
          </Button>
        ) : null}
        {p.canSave && p.dirty && !p.isBaseline && p.onSave ? (
          <Button variant="primary" onClick={p.onSave} pending={p.busy}>
            Save changes
          </Button>
        ) : null}
        {p.canSave ? (
          <Button
            variant={p.dirty && !p.isBaseline ? "secondary" : "primary"}
            onClick={p.onSaveAs}
            pending={p.busy}
          >
            <Save aria-hidden size={14} />
            Save as scenario
          </Button>
        ) : null}
        {p.canSave && !p.isBaseline && p.onRename ? (
          <Button variant="ghost" icon onClick={p.onRename} aria-label="Rename scenario">
            <Pencil aria-hidden size={14} />
          </Button>
        ) : null}
        {p.canSave && !p.isBaseline && p.onDelete ? (
          <Button variant="ghost" icon onClick={p.onDelete} aria-label="Delete scenario">
            <Trash2 aria-hidden size={14} />
          </Button>
        ) : null}
        {p.onExport ? (
          <Menu>
            <MenuTrigger asChild>
              <Button variant="ghost" icon aria-label="More actions">
                <MoreHorizontal aria-hidden size={16} />
              </Button>
            </MenuTrigger>
            <MenuContent align="end">
              <MenuItem
                disabled={p.exporting}
                onSelect={() => {
                  p.onExport?.("csv");
                }}
              >
                <Download aria-hidden size={14} /> Export line items, CSV
              </MenuItem>
              <MenuItem
                disabled={p.exporting}
                onSelect={() => {
                  p.onExport?.("json");
                }}
              >
                <Download aria-hidden size={14} /> Export scenario, JSON
              </MenuItem>
            </MenuContent>
          </Menu>
        ) : null}
      </div>
      <span role="status" className="sr-only">
        {p.pending ? "Updating" : ""}
      </span>
      {p.pending ? (
        <span aria-hidden className="absolute inset-x-0 -bottom-px h-0.5 overflow-hidden">
          {percentDone(p.progress) === null ? (
            <span className="block h-full w-1/3 animate-[sw-progress_1.1s_ease-in-out_infinite] bg-ink" />
          ) : (
            <span
              className="block h-full bg-ink transition-[width] duration-[var(--dur-meter)] ease-out"
              style={{ width: `${String(percentDone(p.progress))}%` }}
            />
          )}
        </span>
      ) : null}
    </div>
  );
}
