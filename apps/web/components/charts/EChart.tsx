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
import { useEffect, useId, useMemo, useRef, useState } from "react";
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

/**
 * Thin typed wrapper: themes the chart from the tokens, follows dark mode, resizes with its
 * box, and carries the same numbers in a data table that screen readers reach through
 * aria-describedby and sighted people can show.
 */
export function EChart({ title, build, height = 260 }: EChartProps) {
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
    if (spec) chart.current?.setOption(spec.option, { notMerge: true });
  }, [spec]);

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
      <div
        ref={box}
        role="img"
        aria-label={title}
        aria-describedby={tableId}
        style={{ height }}
        className={showTable ? "hidden" : "w-full"}
      />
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
