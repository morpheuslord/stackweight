"use client";

import { useId, useMemo, useState } from "react";
import { between } from "@/components/load/Between";
import { useWidth } from "@/components/history/useWidth";
import { ticksFor } from "@/components/compare/DayChart";
import type { Namer } from "@/components/scaling/TimeBar";
import type { Timeline } from "@/lib/api/types";
import { nameOf } from "@/lib/scaling";
import { rateText } from "@/lib/history/flow";
import { moment, numbered, offered } from "@/lib/overtime";
import { duration as ms } from "@/lib/format";

const PAD = { left: 54, right: 10 };
const LOAD = { top: 30, height: 96 };
const USE = { top: 168, height: 150 };
const H = 344;

/** The fullest of a limit's series, in percent. */
const fullest = (use: number[]) => Math.max(0, ...use) * 100;

/** Requests over the time on top, and how full one limit is underneath, on the same clock. */
export function OverTimeChart({ t, name = nameOf }: { t: Timeline; name?: Namer }) {
  const [box, w] = useWidth(860);
  const id = useId();
  const [picked, setPicked] = useState<string | null>(null);
  const [at, setAt] = useState<number | null>(null);
  const keys = t.limits.map((l) => `${l.address}|${l.limit}`);
  const chosen = Math.max(0, picked === null ? 0 : keys.indexOf(picked));
  const limit = t.limits[chosen];
  /** "CPU", with the part in front where several have a limit of that name. */
  const labelOf = (l: Timeline["limits"][number]) =>
    t.limits.filter((x) => x.label === l.label).length > 1
      ? `${name(l.members[0] ?? l.address)} ${l.label}`
      : l.label;
  const { asked, served } = useMemo(() => offered(t), [t]);
  const marks = useMemo(() => numbered(t).slice(0, 9), [t]);
  const n = t.times_s.length;
  const span = t.profile.duration_s || 1;
  const x = (s: number) => PAD.left + ((w - PAD.left - PAD.right) * s) / span;
  const topLoad = Math.max(...asked, 0.001) * 1.12;
  const yl = (v: number) => LOAD.top + LOAD.height * (1 - v / topLoad);
  const topUse = Math.max(limit ? fullest(limit.use) : 0, 112) * 1.06;
  const yu = (p: number) => USE.top + USE.height * (1 - p / topUse);
  const line = (values: number[], y: (v: number) => number) =>
    values
      .map((v, i) => `${i ? "L" : "M"}${x(t.times_s[i] ?? 0).toFixed(1)} ${y(v).toFixed(1)}`)
      .join("");
  const end = x(t.times_s[n - 1] ?? 0).toFixed(1);
  const start = x(t.times_s[0] ?? 0).toFixed(1);
  const pct = limit ? limit.use.map((u) => u * 100) : [];
  const shown = at === null ? null : Math.max(0, Math.min(n - 1, at));
  const axis = (w < 480 ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map((s) => s * span);
  const p95 = (i: number) => Math.max(0, ...t.actions.map((a) => a.p95_ms[i] ?? 0));
  /** Close to a limit chance decides, so the slowest action's time is given as a range. */
  const slowest = (i: number) => {
    const top = p95(i);
    const a = t.actions.find((x) => (x.p95_ms[i] ?? 0) === top);
    return between(a?.p95_low_ms?.[i], a?.p95_high_ms?.[i]) ?? ms(top);
  };
  const move = (px: number) => {
    const s = ((px - PAD.left) / Math.max(1, w - PAD.left - PAD.right)) * span;
    const i = t.times_s.findIndex((v) => v >= s);
    setAt(i < 0 ? n - 1 : i);
  };
  const read =
    shown === null
      ? null
      : [
          moment(t.times_s[shown] ?? 0, t.profile),
          `${rateText(asked[shown] ?? 0)} requests/s`,
          (asked[shown] ?? 0) - (served[shown] ?? 0) > 0.05
            ? `${rateText((asked[shown] ?? 0) - (served[shown] ?? 0))} fail`
            : "",
          limit ? `${String(Math.round(pct[shown] ?? 0))}% of ${labelOf(limit)}` : "",
          `slowest answers ${slowest(shown)}`,
        ].filter(Boolean);
  return (
    <section className="sheet" aria-label="The load over time">
      <div className="hx-tools">
        <h2 className="font-semibold">Through the time</h2>
        <div className="hx-chips max-w-full" role="group" aria-label="Which limit to draw">
          {t.limits.slice(0, 8).map((l, i) => (
            <button
              key={keys[i]}
              type="button"
              aria-pressed={i === chosen}
              onClick={() => {
                setPicked(keys[i] ?? null);
              }}
            >
              {labelOf(l)}
            </button>
          ))}
        </div>
      </div>
      <div className="px-5 pt-2 pb-3">
        <p className="min-h-[20px] text-caption text-ink-2" aria-live="off">
          {read ? read.join(", ") : "Point at the chart to read a moment."}
        </p>
        <div ref={box}>
          <svg
            className="block w-full"
            height={H}
            viewBox={`0 0 ${String(w)} ${String(H)}`}
            role="img"
            aria-label={`Requests a second, up to ${rateText(Math.max(...asked))}${limit ? `, and ${labelOf(limit)}, up to ${String(Math.round(fullest(limit.use)))}%` : ""}`}
            onPointerMove={(e) => {
              move(e.clientX - e.currentTarget.getBoundingClientRect().left);
            }}
            onPointerLeave={() => {
              setAt(null);
            }}
          >
            <defs>
              <pattern
                id={`${id}h`}
                width="6"
                height="6"
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(45)"
              >
                <rect width="6" height="6" fill="var(--band-high)" opacity=".16" />
                <line y2="6" stroke="var(--band-high)" strokeWidth="2.5" />
              </pattern>
              <clipPath id={`${id}o`}>
                <rect x={0} y={0} width={w} height={Math.max(0, yu(100))} />
              </clipPath>
            </defs>
            {t.events.map((e) => (
              <g key={`${e.label}-${String(e.at_s)}`}>
                <rect
                  x={x(e.at_s)}
                  y={LOAD.top}
                  width={Math.max(2, x(e.at_s + e.lasts_s) - x(e.at_s))}
                  height={USE.top + USE.height - LOAD.top}
                  fill="var(--ink)"
                  fillOpacity={0.07}
                />
                <text className="hx-axis" x={x(e.at_s) + 4} y={USE.top - 14}>
                  {e.label}
                </text>
              </g>
            ))}
            <text className="hx-axis" x={0} y={yl(Math.max(...asked)) + 4}>
              {rateText(Math.max(...asked))}/s
            </text>
            <line
              x1={PAD.left}
              x2={w - PAD.right}
              y1={yl(0)}
              y2={yl(0)}
              stroke="var(--line-strong)"
            />
            {/* What was asked for and not answered is the hatched part above the solid line. */}
            <path
              d={`${line(asked, yl)}L${end} ${String(yl(0))}L${start} ${String(yl(0))}Z`}
              fill={`url(#${id}h)`}
            />
            <path
              d={`${line(served, yl)}L${end} ${String(yl(0))}L${start} ${String(yl(0))}Z`}
              fill="var(--surface)"
            />
            <path
              d={`${line(served, yl)}L${end} ${String(yl(0))}L${start} ${String(yl(0))}Z`}
              fill="var(--ink)"
              fillOpacity={0.09}
            />
            <path d={line(asked, yl)} fill="none" stroke="var(--ink)" strokeWidth={2} />
            {ticksFor(topUse).map((v) => (
              <g key={v}>
                <line
                  x1={PAD.left}
                  x2={w - PAD.right}
                  y1={yu(v)}
                  y2={yu(v)}
                  stroke={v === 100 ? "var(--ink)" : "var(--line)"}
                  strokeWidth={v === 100 ? 1.25 : 1}
                />
                <text className="hx-axis" x={0} y={yu(v) + 4}>
                  {v}%
                </text>
              </g>
            ))}
            {limit ? (
              <>
                <path
                  d={`${line(pct, yu)}L${end} ${String(yu(0))}L${start} ${String(yu(0))}Z`}
                  fill={`url(#${id}h)`}
                  clipPath={`url(#${id}o)`}
                />
                <path d={line(pct, yu)} fill="none" stroke="var(--ink)" strokeWidth={2.25} />
              </>
            ) : null}
            {marks.map(({ n: number, finding }, i) => {
              // Markers that would touch step down a row.
              const px = Math.min(w - 12, Math.max(PAD.left, x(finding.at_s)));
              const near = marks
                .slice(0, i)
                .filter((m) => Math.abs(x(m.finding.at_s) - x(finding.at_s)) < 20).length;
              return (
                <g key={number} aria-hidden>
                  <line
                    x1={px}
                    x2={px}
                    y1={14}
                    y2={USE.top + USE.height}
                    stroke="var(--ink)"
                    strokeDasharray="2 3"
                    strokeOpacity={0.45}
                  />
                  <circle cx={px + near * 20} cy={12} r={9} fill="var(--ink)" />
                  <text
                    x={px + near * 20}
                    y={16}
                    textAnchor="middle"
                    style={{ font: "600 11px var(--font-sans)", fill: "var(--paper)" }}
                  >
                    {number}
                  </text>
                </g>
              );
            })}
            {axis.map((s, i) => (
              <text
                key={s}
                className="hx-axis"
                x={x(s)}
                y={H - 6}
                textAnchor={i === 0 ? "start" : i === axis.length - 1 ? "end" : "middle"}
              >
                {i === axis.length - 1 && t.profile.kind === "day" ? "24:00" : moment(s, t.profile)}
              </text>
            ))}
            {shown === null ? null : (
              <line
                x1={x(t.times_s[shown] ?? 0)}
                x2={x(t.times_s[shown] ?? 0)}
                y1={LOAD.top}
                y2={USE.top + USE.height}
                stroke="var(--ink)"
              />
            )}
          </svg>
        </div>
      </div>
      <p className="hx-foot">
        Above, what is asked for. Below, how full the chosen part is. Hatched red is what it could
        not take.
      </p>
    </section>
  );
}
