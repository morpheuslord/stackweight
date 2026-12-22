"use client";

import { useId, useRef } from "react";
import { gsap } from "gsap";
import { useGsap } from "@/lib/motion";
import { bandOf } from "@/lib/lenses/bands";

/**
 * Sheet 01: an isometric section through a stack. Four slabs (edge, network, compute, data)
 * carry their resources as blocks; each slab's sides are filled with the pattern of its load
 * band, and a leader runs to a label with the load printed. Decorative: the figure is also
 * described in its label.
 */
const COS = Math.cos(Math.PI / 6);
const SIN = Math.sin(Math.PI / 6);
const OX = 200;
const OY = 330;
const W = 210;
const D = 140;
const T = 14;

type Pt = [number, number];
const iso = (x: number, y: number, z: number): Pt => [OX + (x - y) * COS, OY + (x + y) * SIN - z];
const pts = (list: Pt[]) => list.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");

interface Slab {
  name: string;
  z: number;
  load: number;
  items: [number, number, number, number, number][];
  sub: string;
}

const SLABS: Slab[] = [
  {
    name: "data",
    z: 0,
    load: 208,
    items: [
      [28, 74, 72, 52, 30],
      [118, 74, 72, 52, 30],
    ],
    sub: "db primary, db standby",
  },
  {
    name: "compute",
    z: 96,
    load: 71,
    items: [
      [18, 84, 52, 42, 34],
      [80, 84, 52, 42, 34],
      [142, 84, 52, 42, 34],
    ],
    sub: "api ×3, t3.large",
  },
  {
    name: "network",
    z: 192,
    load: 48,
    items: [
      [36, 86, 62, 42, 16],
      [118, 86, 58, 42, 16],
    ],
    sub: "alb, nat-a",
  },
  { name: "edge", z: 288, load: 12, items: [[78, 76, 72, 52, 12]], sub: "cdn, waf" },
];

function Box({
  x,
  y,
  z,
  w,
  d,
  h,
  top,
  left,
  right,
  sw,
}: {
  x: number;
  y: number;
  z: number;
  w: number;
  d: number;
  h: number;
  top: string;
  left: string;
  right: string;
  sw: number;
}) {
  const common = { stroke: "var(--ink)", strokeWidth: sw, strokeLinejoin: "round" as const };
  return (
    <>
      <polygon
        points={pts([
          iso(x, y + d, z),
          iso(x + w, y + d, z),
          iso(x + w, y + d, z + h),
          iso(x, y + d, z + h),
        ])}
        fill={left}
        {...common}
      />
      <polygon
        points={pts([
          iso(x + w, y, z),
          iso(x + w, y + d, z),
          iso(x + w, y + d, z + h),
          iso(x + w, y, z + h),
        ])}
        fill={right}
        {...common}
      />
      <polygon
        points={pts([
          iso(x, y, z + h),
          iso(x + w, y, z + h),
          iso(x + w, y + d, z + h),
          iso(x, y + d, z + h),
        ])}
        fill={top}
        {...common}
      />
    </>
  );
}

export function SectionDrawing({ className }: { className?: string }) {
  const uid = useId().replace(/:/g, "");
  const ref = useRef<SVGSVGElement>(null);
  const id = (k: string) => `${uid}-${k}`;
  const fill = { low: `url(#${id("hl")})`, mid: `url(#${id("hm")})`, high: `url(#${id("hh")})` };

  useGsap(ref, (self) => {
    const q = self.selector as ((selector: string) => Element[]) | undefined;
    if (!q) return;
    // Slabs land from the bottom up; leaders draw out; labels fade in last.
    const tl = gsap.timeline();
    tl.from(q("[data-slab]"), {
      y: -26,
      opacity: 0,
      duration: 0.55,
      ease: "power3.out",
      stagger: 0.12,
    })
      .from(q("[data-leader]"), { strokeDashoffset: 420, duration: 0.5, stagger: 0.08 }, "-=0.25")
      .from(q("[data-label]"), { opacity: 0, x: -6, duration: 0.35, stagger: 0.08 }, "-=0.4");
  });

  const x0 = iso(0, D, 0)[0] - 34;
  const ytop = iso(0, D, 288 + T)[1];
  const ybot = iso(0, D, 0)[1];

  return (
    <svg
      ref={ref}
      viewBox="0 0 820 510"
      width="820"
      height="510"
      role="img"
      aria-label="A stack drawn as four slabs, edge, network, compute and data, each marked with its load at peak: edge 12%, network 48%, compute 71%, data 208%."
      className={className}
    >
      <defs>
        <pattern
          id={id("hm")}
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="6" height="6" fill="var(--band-mid-weak)" />
          <line x1="0" y1="0" x2="0" y2="6" stroke="var(--band-mid)" strokeWidth="1.4" />
        </pattern>
        <pattern
          id={id("hh")}
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="6" height="6" fill="var(--band-high-weak)" />
          <line x1="0" y1="0" x2="0" y2="6" stroke="var(--band-high)" strokeWidth="1.3" />
          <line x1="0" y1="0" x2="6" y2="0" stroke="var(--band-high)" strokeWidth="1.3" />
        </pattern>
        <pattern
          id={id("sm")}
          width="4.5"
          height="4.5"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="4.5" height="4.5" fill="var(--band-mid)" />
          <line x1="0" y1="0" x2="0" y2="4.5" stroke="var(--hatch)" strokeWidth="1.5" />
        </pattern>
        <pattern
          id={id("sh")}
          width="4.5"
          height="4.5"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="4.5" height="4.5" fill="var(--band-high)" />
          <line x1="0" y1="0" x2="0" y2="4.5" stroke="var(--hatch)" strokeWidth="1.5" />
          <line x1="0" y1="0" x2="4.5" y2="0" stroke="var(--hatch)" strokeWidth="1.5" />
        </pattern>
        <pattern id={id("hl")} width="6" height="6" patternUnits="userSpaceOnUse">
          <rect width="6" height="6" fill="var(--band-low-weak)" />
          <circle cx="3" cy="3" r="0.9" fill="var(--band-low)" />
        </pattern>
      </defs>
      {SLABS.map((s) => {
        const band = bandOf(s.load / 100);
        const [ax, ay] = iso(W, D * 0.15, s.z + T / 2);
        return (
          <g key={s.name}>
            <g data-slab>
              <Box
                x={0}
                y={0}
                z={s.z}
                w={W}
                d={D}
                h={T}
                top="var(--surface)"
                left={fill[band]}
                right={fill[band]}
                sw={1.1}
              />
              {s.items.map(([x, y, w, d, h]) => (
                <Box
                  key={`${String(x)}-${String(y)}`}
                  x={x}
                  y={y}
                  z={s.z + T}
                  w={w}
                  d={d}
                  h={h}
                  top="var(--surface)"
                  left="var(--surface-3)"
                  right="var(--surface-2)"
                  sw={1}
                />
              ))}
            </g>
            <path
              data-leader
              d={`M${ax.toFixed(1)},${ay.toFixed(1)} L552,${ay.toFixed(1)}`}
              fill="none"
              stroke="var(--ink-3)"
              strokeWidth="1"
              strokeDasharray="420"
            />
            <circle cx={ax} cy={ay} r="2.5" fill="var(--ink)" />
            <g data-label transform={`translate(560 ${(ay - 4).toFixed(1)})`}>
              <text fontSize="13" fontWeight="600" fill="var(--ink)">
                {s.name}
                <tspan dx="8" fill={`var(--band-${band})`} className="type-figure" fontWeight="600">
                  {s.load}%
                </tspan>
              </text>
              <rect
                x={s.name.length * 7.4 + 24 + (String(s.load).length + 1) * 6.6}
                y="-10"
                width="11"
                height="11"
                rx="2"
                fill={
                  band === "low"
                    ? "var(--band-low)"
                    : band === "mid"
                      ? `url(#${id("sm")})`
                      : `url(#${id("sh")})`
                }
              />
              <text y="17" fontFamily="var(--font-mono)" fontSize="11.5" fill="var(--ink-3)">
                {s.sub}
              </text>
            </g>
          </g>
        );
      })}
      <g stroke="var(--ink-3)" strokeWidth="1">
        <line x1={x0} y1={ytop} x2={x0} y2={ybot} />
        <line x1={x0 - 6} y1={ytop} x2={x0 + 6} y2={ytop} />
        <line x1={x0 - 6} y1={ybot} x2={x0 + 6} y2={ybot} />
      </g>
      <text
        x={x0 - 12}
        y={(ytop + ybot) / 2}
        transform={`rotate(-90 ${String(x0 - 12)} ${String((ytop + ybot) / 2)})`}
        textAnchor="middle"
        fontFamily="var(--font-mono)"
        fontSize="11"
        fontWeight="500"
        fill="var(--ink-3)"
      >
        request path, users to data
      </text>
    </svg>
  );
}
