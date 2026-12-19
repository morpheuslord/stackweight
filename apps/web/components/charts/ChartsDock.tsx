"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import { useCallback, useState, type ReactNode } from "react";
import { panelId, tabId, Tabs } from "@/components/ui/Tabs";
import type { Comparison, Evaluation, GraphView } from "@/lib/api/types";
import {
  toHeatmap,
  toRadar,
  toSankey,
  toSunburst,
  toSweep,
  toTimeOfDay,
  toWaterfall,
  type ChartPalette,
} from "@/lib/charts/adapters";
import { EChart } from "./EChart";

type TabIdT =
  "overview" | "division" | "bottlenecks" | "sunburst" | "sweep" | "heatmap" | "waterfall" | "time";

interface DockProps {
  evaluation: Evaluation;
  view: GraphView;
  comparison: Comparison | null;
  open: boolean;
  onToggle: () => void;
}

const ID = "charts";

/** Bottom dock of chart tabs over the current scenario. */
export function ChartsDock({ evaluation, view, comparison, open, onToggle }: DockProps) {
  const [tab, setTab] = useState<TabIdT>("overview");
  const { load, estimate } = evaluation;
  const radarAddresses = [...new Set(load.bottlenecks.map((b) => b.address))]
    .filter((a) => !a.includes("#"))
    .slice(0, 3);

  const sankey = useCallback(
    (p: ChartPalette) => toSankey(load.division, p, view),
    [load.division, view],
  );
  const radarKey = radarAddresses.join("|");
  const radar = useCallback(
    (p: ChartPalette) => toRadar(load.resources, radarKey.split("|"), p, view),
    [load.resources, radarKey, view],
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

  const pendingSweep = evaluation.sweep_status === "pending" || !load.sweep;
  const calculating = (
    <p role="status" className="grid h-[260px] place-items-center text-caption text-ink-3">
      Calculating…
    </p>
  );

  const items: { id: TabIdT; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "division", label: "Division" },
    { id: "bottlenecks", label: "Bottlenecks" },
    { id: "sunburst", label: "Cost sunburst" },
    { id: "sweep", label: "Load sweep" },
    { id: "heatmap", label: "Heatmap" },
    { id: "waterfall", label: "Waterfall" },
    ...(load.time_profile ? [{ id: "time" as const, label: "Time of day" }] : []),
  ];

  return (
    <section aria-label="Charts" className="border-t border-line bg-surface">
      <div className="flex items-center gap-3 px-3 py-1.5">
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={open}
          aria-controls="charts-body"
          className="inline-flex items-center gap-1 rounded-control px-2 py-1 text-caption font-medium text-ink-2 hover:bg-surface-3"
        >
          {open ? <ChevronDown aria-hidden size={14} /> : <ChevronUp aria-hidden size={14} />}
          {open ? "Hide charts" : "Show charts"}
        </button>
        {open ? (
          <Tabs
            idBase={ID}
            label="Chart"
            items={items}
            value={tab}
            onChange={setTab}
            className="overflow-x-auto"
          />
        ) : null}
      </div>
      {open ? (
        <div id="charts-body" className="px-4 pb-4">
          <div role="tabpanel" id={panelId(ID, tab)} aria-labelledby={tabId(ID, tab)}>
            {tab === "overview" ? (
              <div className="grid gap-4 lg:grid-cols-3">
                <Card>
                  <EChart title="Which driver loads which resource" build={sankey} />
                </Card>
                <Card>
                  <EChart title="Capacity used per dimension at peak" build={radar} />
                </Card>
                <Card>
                  {pendingSweep ? (
                    calculating
                  ) : (
                    <EChart title="Load and cost as users grow" build={sweep} />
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
                  <EChart title="Capacity used per dimension at peak" build={radar} height={300} />
                ) : null}
                {tab === "sunburst" ? (
                  <EChart
                    title="Monthly cost by provider, service, resource and component"
                    build={sunburst}
                    height={300}
                  />
                ) : null}
                {tab === "sweep" ? (
                  pendingSweep ? (
                    calculating
                  ) : (
                    <EChart
                      title="Utilisation and monthly cost as users grow"
                      build={sweep}
                      height={300}
                    />
                  )
                ) : null}
                {tab === "heatmap" ? (
                  pendingSweep ? (
                    calculating
                  ) : (
                    <EChart
                      title="Utilisation by resource and load level"
                      build={heatmap}
                      height={300}
                    />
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
      ) : null}
    </section>
  );
}

function Card({ children }: { children: ReactNode }) {
  return (
    <div className="min-w-0 rounded-panel border border-line bg-surface-2 p-3">{children}</div>
  );
}
