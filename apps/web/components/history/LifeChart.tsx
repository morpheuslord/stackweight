"use client";

import Link from "next/link";
import type { ResourceVersion } from "@/lib/api/types";
import { dollars } from "@/lib/history/format";
import { useWidth } from "./useWidth";

const H = 170;

/** Events under the axis, as in the history's own chart. */
const LETTER: Record<ResourceVersion["kind"], string> = {
  scan: "",
  load: "L",
  prices: "$",
  update: "?",
  settings: "S",
};

/** One resource's price as steps, with a link to what each scan changed. */
export function LifeChart({
  versions,
  hrefOf,
}: {
  versions: ResourceVersion[];
  hrefOf: (v: ResourceVersion, i: number) => string | null;
}) {
  const [box, w] = useWidth(900);
  const n = Math.max(1, versions.length - 1);
  const top = Math.max(...versions.map((v) => v.usd ?? 0), 1) * 1.12;
  const x = (i: number) => 28 + ((w - 60) * i) / n;
  const y = (v: number) => 34 + (H - 66) * (1 - v / top);
  const there = (v: ResourceVersion) => v.status !== "removed" && v.usd !== null;
  let path = "";
  let on = false;
  versions.forEach((v, i) => {
    const at = there(v) ? y(v.usd ?? 0) : y(0);
    if (!on && there(v))
      path += `M${x(i).toFixed(1)} ${(i ? y(0) : at).toFixed(1)}V${at.toFixed(1)}`;
    else if (on) path += `H${x(i).toFixed(1)}V${at.toFixed(1)}`;
    on = there(v);
  });
  // With many scans only the ones where the price moved carry a figure.
  const gap = (w - 60) / n;
  const labelled = versions.map((v, i) => {
    const before = versions[i - 1];
    return gap >= 58 || i === 0 || i === versions.length - 1 || before?.usd !== v.usd;
  });
  // What a dot says; the ones that would run into the figure before them say nothing.
  const said = versions.map((v) =>
    v.status === "removed" ? "removed" : v.usd === null ? "not priced" : dollars(v.usd),
  );
  const shown = said.reduce<{ edge: number; at: Set<number> }>(
    (a, text, i) => {
      const half = text.length * 3.6;
      if (!labelled[i] || x(i) - half <= a.edge) return a;
      return { edge: x(i) + half + 4, at: a.at.add(i) };
    },
    { edge: -Infinity, at: new Set() },
  ).at;
  const every = Math.max(1, Math.ceil(30 / gap));
  return (
    <div ref={box} className="mt-2" style={{ height: H }}>
      <svg
        viewBox={`0 0 ${String(w)} ${String(H)}`}
        className="block w-full overflow-visible"
        height={H}
      >
        <title>Price of this resource, scan by scan</title>
        <line x1={14} x2={w - 14} y1={y(0)} y2={y(0)} stroke="var(--line-strong)" />
        <path d={path} fill="none" stroke="var(--ink)" strokeWidth={2.25} strokeLinejoin="round" />
        {versions.map((v, i) => {
          const at = there(v) ? y(v.usd ?? 0) : y(0);
          const before = versions[i - 1];
          const text = said[i] ?? "";
          const falls = there(v) && (v.usd ?? 0) < (before?.usd ?? 0);
          const href = hrefOf(v, i);
          const dot = (
            <>
              <circle
                className="hx-halo"
                cx={x(i)}
                cy={at}
                r={11}
                fill="var(--ink)"
                fillOpacity={0}
              />
              <circle
                className="hx-dot"
                cx={x(i)}
                cy={at}
                r={gap < 14 ? 2.5 : 4.5}
                fill={there(v) ? "var(--ink)" : "var(--surface)"}
                stroke="var(--ink)"
                strokeWidth={1.5}
              />
              {shown.has(i) ? (
                <text className="hx-value" textAnchor="middle" x={x(i)} y={at + (falls ? 20 : -11)}>
                  {text}
                </text>
              ) : null}
            </>
          );
          return (
            <g key={v.id}>
              {i % every === 0 || i === versions.length - 1 ? (
                <text className="hx-axis" textAnchor="middle" x={x(i)} y={H - 8}>
                  {v.number === null ? LETTER[v.kind] : `#${String(v.number)}`}
                </text>
              ) : null}
              {href ? (
                <Link
                  href={href}
                  className="hx-point"
                  aria-label={`${v.number === null ? "" : `Scan ${String(v.number)}, `}${text}, ${v.title}`}
                >
                  {dot}
                </Link>
              ) : (
                dot
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}
