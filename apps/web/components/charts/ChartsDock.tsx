"use client";

import { ChartColumn, ChevronDown, ChevronUp, X } from "lucide-react";
import { useCallback, useState, type ReactNode } from "react";
import { CalcProgressView } from "@/components/ui/CalcProgress";
import { panelId, tabId, Tabs } from "@/components/ui/Tabs";
import type { Comparison, Evaluation, GraphView } from "@/lib/api/types";
import {
  toCapacity,
  toHeatmap,
  toSankey,
  toSunburst,
  toSweep,
  toTimeOfDay,
  toWaterfall,
  type ChartPalette,
} from "@/lib/charts/adapters";
import type { CalcProgress } from "@/lib/progress";
import { ClusterTables } from "./ClusterTables";
import { EChart } from "./EChart";

type TabIdT =
  | "overview"
  | "division"
  | "bottlenecks"
  | "sunburst"
  | "nodes"
  | "sweep"
  | "heatmap"
  | "waterfall"
  | "time";

interface DockProps {
  evaluation: Evaluation;
  view: GraphView;
  comparison: Comparison | null;
  /** Progress of the sweep while it is computed. */
  sweepProgress?: CalcProgress | null;
  onClose: () => void;
}

const ID = "charts";

/** The quiet switch at the right end of the workspace status bar that opens the charts sheet. */
export function ChartsToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      aria-controls="charts-body"
      aria-label={open ? "Hide charts" : "Show charts"}
      className="-mr-2 inline-flex h-[22px] items-center gap-1.5 rounded-chip border border-transparent px-2 text-caption text-ink-2 hover:border-line hover:text-ink focus-visible:shadow-[var(--ring)] focus-visible:outline-none aria-expanded:border-line-2 aria-expanded:bg-surface-3 aria-expanded:text-ink"
    >
      <ChartColumn aria-hidden size={13} />
      Charts
      {open ? <ChevronDown aria-hidden size={12} /> : <ChevronUp aria-hidden size={12} />}
    </button>
  );
}

/** The charts sheet above the status bar: chart tabs over the current scenario. */
export function ChartsDock({ evaluation, view, comparison, sweepProgress, onClose }: DockProps) {
  const [tab, setTab] = useState<TabIdT>("overview");
  const { load, estimate } = evaluation;
  const clusters = estimate.clusters ?? [];

  const sankey = useCallback(
    (p: ChartPalette, width: number) => toSankey(load.division, p, view, undefined, width),
    [load.division, view],
  );
  const capacity = useCallback(
    (p: ChartPalette) => toCapacity(load.resources, p, view),
    [load.resources, view],
  );
  const sunburst = useCallback(
    (p: ChartPalette) => toSunburst(estimate, p, view),
    [estimate, view],
  );
  const sweep = useCallback(
    (p: ChartPalette) =>
      load.sweep ? toSweep(load.sweep, load.bottlenecks, p, view) : toTimeOfDay(evaluation, p),
    [load, view, evaluation],
  );
  const heatmap = useCallback(
    (p: ChartPalette) => (load.sweep ? toHeatmap(load.sweep, p, view) : toTimeOfDay(evaluation, p)),
    [load, view, evaluation],
  );
  const waterfall = useCallback(
    (p: ChartPalette) =>
      comparison ? toWaterfall(comparison, p, view) : toTimeOfDay(evaluation, p),
    [comparison, view, evaluation],
  );
  const time = useCallback((p: ChartPalette) => toTimeOfDay(evaluation, p), [evaluation]);

  const noSweep = evaluation.sweep_status === "unavailable";
  const partialSweep = evaluation.sweep_status === "partial" && load.sweep !== null;
  const pendingSweep =
    !noSweep && !partialSweep && (evaluation.sweep_status === "pending" || !load.sweep);
  // The first, coarse points are drawn while the rest are computed.
  const refining = partialSweep ? (
    <div className="mb-1 flex items-center gap-2 text-micro text-ink-3" data-sweep-refining="">
      <CalcProgressView
        variant="inline"
        label="Load sweep progress"
        idle="Refining"
        progress={sweepProgress}
      />
      <span>
        Showing the first {load.sweep?.scales.length ?? 0} points; the rest are on their way.
      </span>
    </div>
  ) : null;
  const calculating = noSweep ? (
    <p role="status" className="grid h-[260px] place-items-center text-caption text-ink-3">
      No sweep: the project has no load definitions to scale.
    </p>
  ) : (
    <div className="grid h-[260px] place-items-center px-6">
      <div className="w-full max-w-sm">
        <span role="status" className="sr-only">
          Calculating the load sweep
        </span>
        <CalcProgressView
          variant="block"
          label="Load sweep progress"
          idle="Calculating…"
          progress={sweepProgress}
        />
      </div>
    </div>
  );

  const items: { id: TabIdT; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "division", label: "Division" },
    { id: "bottlenecks", label: "Bottlenecks" },
    { id: "sunburst", label: "Cost sunburst" },
    ...(clusters.length > 0 ? [{ id: "nodes" as const, label: "Nodes and pods" }] : []),
    { id: "sweep", label: "Load sweep" },
    { id: "heatmap", label: "Heatmap" },
    { id: "waterfall", label: "Waterfall" },
    ...(load.time_profile ? [{ id: "time" as const, label: "Time of day" }] : []),
  ];

  return (
    <section
      aria-label="Charts"
      id="charts-body"
      className="border-t border-line-2 bg-surface shadow-[0_-8px_24px_-16px_rgb(0_0_0/0.18)]"
    >
      <div className="flex items-center gap-4 border-b border-line px-4">
        <span className="eyebrow shrink-0">Charts</span>
        <Tabs
          idBase={ID}
          label="Chart"
          items={items}
          value={tab}
          onChange={setTab}
          variant="underline"
          size="sm"
          className="min-w-0 flex-1 overflow-x-auto border-b-0"
        />
        <button
          type="button"
          onClick={onClose}
          aria-label="Hide charts"
          className="icon-btn size-7 shrink-0"
        >
          <X aria-hidden size={14} />
        </button>
      </div>
      <div className="px-4 pt-3 pb-4">
        <div role="tabpanel" id={panelId(ID, tab)} aria-labelledby={tabId(ID, tab)}>
          {tab === "overview" ? (
            <div className="grid gap-4 lg:grid-cols-3">
              <Card>
                <EChart title="Which driver loads which resource" build={sankey} />
              </Card>
              <Card>
                <EChart title="Capacity used per dimension at peak" build={capacity} />
              </Card>
              <Card>
                {pendingSweep || noSweep ? (
                  calculating
                ) : (
                  <>
                    {refining}
                    <EChart title="Load and cost as users grow" build={sweep} />
                  </>
                )}
              </Card>
            </div>
          ) : (
            <Card>
              {tab === "division" ? (
                <EChart
                  title="Operations per second, drivers to actions to resources"
                  build={sankey}
                  height={300}
                />
              ) : null}
              {tab === "bottlenecks" ? (
                <EChart title="Capacity used per dimension at peak" build={capacity} height={300} />
              ) : null}
              {tab === "sunburst" ? (
                <EChart
                  title="Monthly cost by provider, service, resource and component"
                  build={sunburst}
                  height={300}
                />
              ) : null}
              {tab === "nodes" ? <ClusterTables clusters={clusters} /> : null}
              {tab === "sweep" ? (
                pendingSweep || noSweep ? (
                  calculating
                ) : (
                  <>
                    {refining}
                    <EChart
                      title="Utilisation and monthly cost as users grow"
                      build={sweep}
                      height={300}
                    />
                  </>
                )
              ) : null}
              {tab === "heatmap" ? (
                pendingSweep || noSweep ? (
                  calculating
                ) : (
                  <>
                    {refining}
                    <EChart
                      title="Utilisation by resource and load level"
                      build={heatmap}
                      height={300}
                    />
                  </>
                )
              ) : null}
              {tab === "waterfall" ? (
                comparison ? (
                  <EChart
                    title={`Monthly cost, ${comparison.base.name} to ${comparison.other.name}`}
                    build={waterfall}
                    height={300}
                  />
                ) : (
                  <p className="grid h-[300px] place-items-center text-caption text-ink-3">
                    Turn on Compare and pick a scenario to see the cost change step by step.
                  </p>
                )
              ) : null}
              {tab === "time" ? (
                <EChart title="Actions per second by hour of day" build={time} height={300} />
              ) : null}
            </Card>
          )}
        </div>
      </div>
    </section>
  );
}

function Card({ children }: { children: ReactNode }) {
  return <div className="min-w-0 rounded-panel border border-line bg-surface p-3">{children}</div>;
}
