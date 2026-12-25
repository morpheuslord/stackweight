"use client";

import { useId } from "react";
import { useWidth } from "@/components/history/useWidth";
import { pct } from "@/lib/history/load";

const H = 230;
const PAD = { left: 42, right: 8, top: 14, bottom: 26 };
const TICKS = [0, 50, 100, 150, 200, 300, 400, 600, 800, 1000, 1500, 2000, 3000, 5000];

/** The percent lines worth drawing under `top`: four to six of them, always with 100%. */
export function ticksFor(top: number): number[] {
  const all = TICKS.filter((t) => t < top);
  if (all.length <= 5) return all;
  const step = Math.ceil(all.length / 5);
  return all.filter(
    (t, i) => t === 0 || t === 100 || (t > 100 && (all.length - 1 - i) % step === 0),
  );
}

/** One limit through the day on both sides; what is over 100% is hatched in red. */
export function DayChart({
  day,
  before,
  after,
  names,
  label,
}: {
  /** Load of each hour as a share of the peak. */
  day: number[];
  before: number | null;
  after: number | null;
  names: [string, string];
  label: string;
}) {
  const [box, w] = useWidth(900);
  const hatch = useId();
  const a = before === null ? null : pct(before);
  const b = after === null ? null : pct(after);
  const top = Math.max(a ?? 0, b ?? 0, 115) * 1.06;
  const step = Math.max(1, w - PAD.left - PAD.right) / Math.max(1, day.length);
  const x = (i: number) => PAD.left + i * step;
  const y = (p: number) => PAD.top + (H - PAD.top - PAD.bottom) * (1 - p / top);
  const line = (p: number) =>
    day
      .map((m, i) =>
        i
          ? `H${x(i).toFixed(1)}V${y(m * p).toFixed(1)}`
          : `M${x(0).toFixed(1)} ${y(m * p).toFixed(1)}`,
      )
      .join("") + `H${(w - PAD.right).toFixed(1)}`;
  const over = (p: number) =>
    day.map((m, i) =>
      m * p > 100 ? (
        <rect
          key={i}
          x={x(i)}
          width={step + 0.3}
          y={y(m * p)}
          height={y(100) - y(m * p)}
          fill={`url(#${hatch})`}
        />
      ) : null,
    );
  const peak = day.indexOf(Math.max(...day));
  const hours = w < 520 ? [0, 6, 12, 18] : [0, 6, 12, 18, 23];
  return (
    <div ref={box} className="px-5 pt-3 pb-1.5">
      <svg
        className="block w-full"
        height={H}
        viewBox={`0 0 ${String(w)} ${String(H)}`}
        role="img"
        aria-label={label}
      >
        <defs>
          <pattern
            id={hatch}
            width="6"
            height="6"
            patternUnits="userSpaceOnUse"
            patternTransform="rotate(45)"
          >
            <rect width="6" height="6" fill="var(--band-high)" opacity=".16" />
            <line y2="6" stroke="var(--band-high)" strokeWidth="2.5" />
          </pattern>
        </defs>
        {ticksFor(top).map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={w - PAD.right} y1={y(t)} y2={y(t)} stroke="var(--line)" />
            <text className="hx-axis" x={0} y={y(t) + 4}>
              {t}%
            </text>
          </g>
        ))}
        {a === null ? null : (
          <>
            {over(a)}
            <path
              d={line(a)}
              fill="none"
              stroke="var(--ink-3)"
              strokeWidth={1.5}
              strokeDasharray="5 3"
            />
          </>
        )}
        {b === null ? null : (
          <>
            {over(b)}
            <path
              d={`${line(b)}V${String(y(0))}H${String(PAD.left)}Z`}
              fill="var(--ink)"
              fillOpacity={0.09}
            />
            <path d={line(b)} fill="none" stroke="var(--ink)" strokeWidth={2.25} />
          </>
        )}
        <line
          x1={PAD.left}
          x2={w - PAD.right}
          y1={y(100)}
          y2={y(100)}
          stroke="var(--ink)"
          strokeWidth={1.25}
        />
        {hours.map((h) => (
          <text key={h} className="hx-axis" textAnchor="middle" x={x(h) + step / 2} y={H - 6}>
            {String(h).padStart(2, "0")}:00
          </text>
        ))}
        {a === null ? null : <Name x={x(peak) - 6} y={y(a) + 4} text={names[0]} />}
        {b === null || a === b ? null : (
          <Name
            x={x(peak) - 6}
            y={a !== null && Math.abs(y(a) - y(b)) < 14 ? y(b) + 18 : y(b) + 4}
            text={names[1]}
          />
        )}
      </svg>
    </div>
  );
}

/** The side's name left of its peak, on a strip of surface so lines don't cross it. */
function Name({ x, y, text }: { x: number; y: number; text: string }) {
  return (
    <text
      className="hx-axis"
      textAnchor="end"
      x={x}
      y={y}
      style={{
        fill: "var(--ink)",
        stroke: "var(--surface)",
        strokeWidth: 4,
        paintOrder: "stroke",
        fontWeight: 600,
      }}
    >
      {text}
    </text>
  );
}
