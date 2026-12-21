"use client";

import {
  BarChart,
  HeatmapChart,
  LineChart,
  RadarChart,
  SankeyChart,
  SunburstChart,
} from "echarts/charts";
import {
  AriaComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  MarkPointComponent,
  RadarComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { Component, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTheme } from "@/components/ui/ThemeToggle";
import type { ChartPalette, ChartSpec } from "@/lib/charts/adapters";
import { readPalette } from "./palette";

echarts.use([
  BarChart,
  HeatmapChart,
  LineChart,
  RadarChart,
  SankeyChart,
  SunburstChart,
  AriaComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  MarkPointComponent,
  RadarComponent,
  TooltipComponent,
  VisualMapComponent,
  SVGRenderer,
]);

interface EChartProps {
  title: string;
  build: (palette: ChartPalette) => ChartSpec;
  height?: number;
}

/** The chart itself; EChart below wraps it in ChartBoundary. */
function EChartView({ title, build, height = 260 }: EChartProps) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const theme = useTheme();
  const tableId = useId();
  const [showTable, setShowTable] = useState(false);
  const spec = useMemo(() => (theme ? build(readPalette()) : null), [build, theme]);

  useEffect(() => {
    if (!box.current) return;
    const instance = echarts.init(box.current, undefined, { renderer: "svg" });
    chart.current = instance;
    const ro = new ResizeObserver(() => {
      instance.resize();
    });
    ro.observe(box.current);
    return () => {
      ro.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!spec || !instance) return;
    if (spec.empty) instance.clear();
    // An option ECharts cannot draw throws here; ChartBoundary keeps the rest of the page.
    else instance.setOption(spec.option, { notMerge: true });
  }, [spec]);
  const note = spec?.empty ?? null;

  return (
    <figure className="flex h-full min-w-0 flex-col">
      <figcaption className="mb-1 flex items-center justify-between gap-2">
        <span className="text-caption font-medium text-ink">{title}</span>
        <button
          type="button"
          onClick={() => {
            setShowTable((v) => !v);
          }}
          aria-expanded={showTable}
          className="rounded-control px-1.5 py-0.5 text-micro font-medium text-accent hover:bg-accent-weak"
        >
          {showTable ? "Show chart" : "Show table"}
        </button>
      </figcaption>
      <div className={showTable ? "hidden" : "relative w-full"} style={{ height }}>
        <div
          ref={box}
          role="img"
          aria-label={title}
          aria-describedby={tableId}
          className="h-full w-full"
        />
        {note && !showTable ? (
          <p className="absolute inset-0 grid place-items-center rounded-control border border-dashed border-line-strong px-6 text-center text-caption text-ink-3">
            {note}
          </p>
        ) : null}
      </div>
      <div id={tableId} className={showTable ? "max-h-[260px] overflow-auto" : "sr-only"}>
        {spec ? (
          <table className="w-full text-caption">
            <caption className="sr-only">{spec.table.caption}</caption>
            <thead>
              <tr>
                {spec.table.headers.map((h) => (
                  <th
                    key={h}
                    scope="col"
                    className="border-b border-line px-2 py-1 text-left font-medium text-ink-3"
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {spec.table.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((c, j) => (
                    <td key={j} className="tnum border-b border-line px-2 py-1">
                      {c}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </div>
    </figure>
  );
}

/** Shown in place of a chart that threw while drawing. */
class ChartBoundary extends Component<{ title: string; height: number; children: ReactNode }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override render() {
    if (!this.state.failed) return this.props.children;
    return (
      <figure className="flex h-full min-w-0 flex-col">
        <figcaption className="mb-1 text-caption font-medium text-ink">
          {this.props.title}
        </figcaption>
        <p
          style={{ height: this.props.height }}
          className="grid place-items-center rounded-control border border-dashed border-line-strong px-6 text-center text-caption text-ink-3"
        >
          This chart could not be drawn from this result.
        </p>
      </figure>
    );
  }
}

/**
 * Thin typed wrapper: themes the chart from the tokens, follows dark mode, resizes with its
 * box, and carries the same numbers in a data table that screen readers reach through
 * aria-describedby and sighted people can show. A chart that fails to draw shows a note
 * instead of taking the page down.
 */
export function EChart(props: EChartProps) {
  return (
    <ChartBoundary title={props.title} height={props.height ?? 260}>
      <EChartView {...props} />
    </ChartBoundary>
  );
}
