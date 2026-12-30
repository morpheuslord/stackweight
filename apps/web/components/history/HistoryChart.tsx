"use client";

import { gsap } from "gsap";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { Tabs } from "@/components/ui/Tabs";
import type { Branch, ChartMetric, HistoryChart as Chart } from "@/lib/api/types";
import { MARGIN, drawChart, type Placed } from "@/lib/history/chart";
import { whole, when } from "@/lib/history/format";
import { EASE, useGsap } from "@/lib/motion";
import { useWidth } from "./useWidth";

const HEIGHT = 218;

/** What moved the price where there was no scan. */
const EVENT = {
  scan: "Scan",
  load: "Load definition changed",
  prices: "Provider prices changed",
  update: "Stackweight was updated",
  settings: "Deployment settings changed",
} as const;

/**
 * The price, or the users held, scan by scan. The main line is drawn as steps, branches as
 * dashed lines from where they started to where they were merged. Every point is a link to
 * what that scan changed.
 */
export function HistoryChart({
  chart,
  branches,
  metric,
  onMetric,
  hrefOf,
  loading,
}: {
  chart: Chart | undefined;
  branches: Branch[];
  metric: ChartMetric;
  onMetric: (m: ChartMetric) => void;
  /** Where a scan's point leads. */
  hrefOf: (number: number) => string;
  loading: boolean;
}) {
  const [box, width] = useWidth(960);
  const plot = useRef<SVGSVGElement>(null);
  const [near, setNear] = useState<string | null>(null);
  const drawing = useMemo(
    () =>
      chart
        ? drawChart(chart.points, branches, { width, height: HEIGHT }, metric, chart.needs)
        : null,
    [chart, branches, width, metric],
  );
  const drawn = Boolean(drawing?.points.length);
  // The main line draws itself once, from the first scan to the last.
  useGsap(plot, () => {
    const line = plot.current?.querySelector<SVGPathElement>("[data-line]");
    if (!line) return;
    const length = line.getTotalLength();
    gsap.fromTo(
      line,
      { strokeDasharray: length, strokeDashoffset: length },
      {
        strokeDashoffset: 0,
        duration: 0.7,
        ease: EASE,
        clearProps: "strokeDasharray,strokeDashoffset",
      },
    );
    const rising = plot.current?.querySelectorAll("[data-rise]");
    if (rising?.length)
      gsap.from(rising, { opacity: 0, duration: 0.3, delay: 0.35, stagger: 0.015 });
  }, [drawn, metric]);
  const tip = drawing?.points.find((p) => p.ref === near);
  const first = drawing?.points.find((p) => p.main && p.kind === "scan");
  const last = [...(drawing?.points ?? [])].reverse().find((p) => p.main && p.kind === "scan");
  const summary =
    first && last
      ? metric === "price"
        ? `Monthly price for each scan. Main goes from ${first.text} at scan ${String(first.number)} to ${last.text} at scan ${String(last.number)}.`
        : `Users each scan can hold. Main goes from ${first.text} at scan ${String(first.number)} to ${last.text} at scan ${String(last.number)}.`
      : "";

  return (
    <section className="sheet hx-chart" aria-labelledby="chart-heading" data-settle>
      <div className="hx-chart-top">
        <h2 id="chart-heading" className="text-h3 font-semibold">
          {metric === "price" ? "Monthly price, scan by scan" : "Users each scan can hold"}
        </h2>
        <Tabs
          idBase="hx-chart"
          label="What the chart shows"
          items={[
            { id: "price", label: "Price" },
            { id: "load", label: "Load" },
          ]}
          value={metric}
          onChange={onMetric}
        />
      </div>
      <div
        ref={box}
        className="hx-plot"
        role="tabpanel"
        id={`hx-chart-panel-${metric}`}
        aria-labelledby={`hx-chart-tab-${metric}`}
        onPointerLeave={() => {
          setNear(null);
        }}
      >
        {drawing && drawn ? (
          <>
            <p className="sr-only">{summary}</p>
            <svg ref={plot} viewBox={`0 0 ${String(width)} ${String(HEIGHT)}`}>
              {drawing.ticks.map((t) => (
                <g key={t.value} aria-hidden>
                  <line
                    x1={MARGIN.left}
                    x2={width - MARGIN.right + 14}
                    y1={t.y}
                    y2={t.y}
                    stroke="var(--line)"
                  />
                  <text className="hx-axis" x={0} y={t.y + 4}>
                    {t.text}
                  </text>
                </g>
              ))}
              {drawing.need ? (
                <g aria-hidden>
                  <line
                    x1={MARGIN.left}
                    x2={width - MARGIN.right + 14}
                    y1={drawing.need.y}
                    y2={drawing.need.y}
                    stroke="var(--ink)"
                    strokeDasharray="5 4"
                  />
                  <text
                    className="hx-axis"
                    style={{ fill: "var(--ink)" }}
                    x={drawing.need.label.x}
                    y={drawing.need.y - 7}
                    textAnchor={drawing.need.label.end ? "end" : "start"}
                  >
                    The peak needs {whole(chart?.needs ?? 0)}
                  </text>
                </g>
              ) : null}
              {drawing.branches.map((b) => (
                <g key={b.name} aria-hidden data-rise>
                  <path
                    d={b.path}
                    fill="none"
                    stroke="var(--line-strong)"
                    strokeWidth={1.5}
                    strokeDasharray="5 4"
                  />
                  {b.label ? (
                    <text
                      className="hx-axis"
                      x={b.label.x}
                      y={b.label.y}
                      textAnchor={b.label.end ? "middle" : "start"}
                    >
                      {b.name}
                    </text>
                  ) : null}
                </g>
              ))}
              <path
                data-line
                aria-hidden
                d={drawing.mainPath}
                fill="none"
                stroke="var(--ink)"
                strokeWidth={2.25}
                strokeLinejoin="round"
              />
              {drawing.axis.map((a) => (
                <text
                  key={a.x}
                  aria-hidden
                  className="hx-axis"
                  textAnchor="middle"
                  x={a.x}
                  y={HEIGHT - 12}
                >
                  {a.text}
                </text>
              ))}
              {drawing.points.map((p) => (
                <ChartDot
                  key={p.ref}
                  point={p}
                  dense={drawing.dense}
                  reach={Math.max(6, Math.min(15, width / drawing.points.length / 2))}
                  href={p.number === null ? null : hrefOf(p.number)}
                  onNear={setNear}
                />
              ))}
            </svg>
            {tip ? <Tip point={tip} width={width} metric={metric} /> : null}
          </>
        ) : (
          <p className="grid h-full place-items-center text-control text-ink-3">
            {loading
              ? "Drawing the chart"
              : metric === "load"
                ? "Say what your users do on the Load page, and each scan shows how many it can hold."
                : "The chart starts with the first priced scan."}
          </p>
        )}
      </div>
    </section>
  );
}

function ChartDot({
  point: p,
  dense,
  reach,
  href,
  onNear,
}: {
  point: Placed;
  dense: boolean;
  reach: number;
  href: string | null;
  onNear: (ref: string | null) => void;
}) {
  const near = {
    onPointerEnter: () => {
      onNear(p.ref);
    },
    onFocus: () => {
      onNear(p.ref);
    },
    onBlur: () => {
      onNear(null);
    },
  };
  const strip = (
    <rect
      x={p.x - reach}
      y={0}
      width={reach * 2}
      height={HEIGHT}
      fill="var(--ink)"
      fillOpacity={0}
    />
  );
  if (href === null)
    return (
      <g {...near} aria-hidden>
        {strip}
        <line x1={p.x} x2={p.x} y1={HEIGHT - 35} y2={HEIGHT - 27} stroke="var(--ink-3)" />
      </g>
    );
  return (
    <Link
      href={href}
      className="hx-point"
      aria-label={`Scan ${String(p.number)}, ${p.text}${p.title ? `, ${p.title}` : ""}`}
      {...near}
    >
      {strip}
      <circle className="hx-halo" cx={p.x} cy={p.y} r={11} fill="var(--ink)" fillOpacity={0} />
      {dense ? null : (
        <circle
          className="hx-dot"
          cx={p.x}
          cy={p.y}
          r={p.main ? 5 : 4}
          fill={p.main ? "var(--ink)" : "var(--surface)"}
          stroke="var(--ink)"
          strokeWidth={1.75}
        />
      )}
      {p.label ? (
        <text className="hx-value" textAnchor="middle" x={p.label.x} y={p.label.y}>
          {p.text}
        </text>
      ) : null}
    </Link>
  );
}

function Tip({ point: p, width, metric }: { point: Placed; width: number; metric: ChartMetric }) {
  const left = p.x > width - 270;
  return (
    <div
      className="hx-tip"
      aria-hidden
      style={{
        top: Math.min(Math.max(p.y - 24, 0), HEIGHT - 86),
        ...(left ? { right: width - p.x + 16 } : { left: p.x + 16 }),
      }}
    >
      <span className="block font-semibold">
        {p.title ?? (p.number === null ? EVENT[p.kind] : `Scan #${String(p.number)}`)}
      </span>
      <span className="hx-num mt-0.5 block text-[15px]">
        {p.text}
        <span className="text-caption font-normal text-ink-3">
          {metric === "price" ? " a month" : " users held"}
        </span>
      </span>
      <span className="block text-ink-3">
        {p.number === null ? "" : `#${String(p.number)} on ${p.branch}, `}
        {when(p.at)}
      </span>
    </div>
  );
}
