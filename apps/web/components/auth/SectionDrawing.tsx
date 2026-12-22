/**
 * The sign-in illustration: a stack drawn as a structural section. Load arrives from the
 * top as moving dashes, each slab's meter fills to its load, and the overloaded slab is
 * cross-hatched and marked "gives way first", as on the diagram. The monthly cost is
 * dimensioned underneath. Decorative: none of it is needed to sign in, so it is hidden from
 * screen readers. Motion stops under prefers-reduced-motion (globals.css).
 */
const SLABS = [
  { y: 92, w: 250, label: "edge", sub: "cdn · waf", note: "500 views/s", load: 0.42, band: "low" },
  {
    y: 176,
    w: 330,
    label: "api ×3",
    sub: "ecs · fargate",
    note: "71% at peak",
    load: 0.71,
    band: "mid",
  },
  {
    y: 264,
    w: 410,
    label: "db primary",
    sub: "rds · db.r6g.large",
    note: "208% at peak",
    load: 1,
    band: "high",
  },
] as const;

const CX = 300;

export function SectionDrawing() {
  return (
    <svg
      viewBox="0 0 620 470"
      className="h-auto w-full max-w-[640px] overflow-visible"
      aria-hidden
      focusable="false"
    >
      <defs>
        <pattern
          id="sd-hatch"
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width="6" height="6" fill="var(--band-mid-weak)" />
          <rect width="2" height="6" fill="var(--band-mid)" />
        </pattern>
        <pattern id="sd-cross" width="6" height="6" patternUnits="userSpaceOnUse">
          <rect width="6" height="6" fill="var(--band-high-weak)" />
          <path
            d="M0 6 L6 0 M-1 1 L1 -1 M5 7 L7 5 M0 0 L6 6"
            stroke="var(--band-high)"
            strokeWidth="1.5"
          />
        </pattern>
        <pattern id="sd-ground" width="10" height="10" patternUnits="userSpaceOnUse">
          <path d="M0 10 L10 0" stroke="var(--ink-3)" strokeWidth="1" />
        </pattern>
        <linearGradient id="sd-fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--accent)" stopOpacity="0" />
          <stop offset="1" stopColor="var(--accent)" stopOpacity="0.9" />
        </linearGradient>
        <marker
          id="sd-arrow"
          viewBox="0 0 8 8"
          refX="4"
          refY="7"
          markerWidth="8"
          markerHeight="8"
          orient="auto"
        >
          <path d="M0 0 L4 8 L8 0" fill="var(--accent)" />
        </marker>
      </defs>

      {/* centre line, as on a section drawing */}
      <line
        x1={CX}
        y1="4"
        x2={CX}
        y2="352"
        stroke="var(--ink-3)"
        strokeWidth="0.8"
        strokeDasharray="14 4 2 4"
        opacity="0.6"
      />

      {/* load arriving: dashes run down each arrow */}
      {[0, 1, 2, 3, 4].map((i) => {
        const x = CX - 120 + i * 60;
        return (
          <g key={i}>
            <line x1={x} y1="14" x2={x} y2="74" stroke="url(#sd-fade)" strokeWidth="1.6" />
            <line
              x1={x}
              y1="14"
              x2={x}
              y2="74"
              stroke="var(--accent)"
              strokeWidth="1.6"
              strokeDasharray="4 10"
              markerEnd="url(#sd-arrow)"
              style={{ animation: `sd-flow 1.1s linear ${String(i * 90)}ms infinite` }}
            />
          </g>
        );
      })}
      <text x={CX - 136} y="26" fill="var(--ink-3)" fontSize="11" textAnchor="end">
        load from 1,000 users
      </text>
      <text
        x={CX - 136}
        y="40"
        fill="var(--ink-3)"
        fontSize="10"
        textAnchor="end"
        fontFamily="var(--font-mono)"
      >
        peak 2.4×
      </text>

      {SLABS.map((s, i) => {
        const x = CX - s.w / 2;
        const meterW = (s.w - 2) * s.load;
        const fill =
          s.band === "high"
            ? "url(#sd-cross)"
            : s.band === "mid"
              ? "url(#sd-hatch)"
              : "var(--band-low)";
        const delay = 160 + i * 170;
        return (
          <g
            key={s.label}
            style={{ animation: `settle 560ms var(--ease-out) ${String(delay)}ms both` }}
          >
            <rect
              x={x + 4}
              y={s.y + 5}
              width={s.w}
              height="62"
              rx="4"
              fill="var(--ink)"
              opacity="0.06"
            />
            <rect
              x={x}
              y={s.y}
              width={s.w}
              height="62"
              rx="4"
              fill="var(--surface)"
              stroke={s.band === "high" ? "var(--band-high)" : "var(--ink)"}
              strokeWidth={s.band === "high" ? 1.8 : 1.3}
            />
            <text
              x={x + 14}
              y={s.y + 25}
              fill="var(--ink)"
              fontSize="15"
              fontWeight="600"
              className="type-figure"
            >
              {s.label}
            </text>
            <text
              x={x + 14}
              y={s.y + 40}
              fill="var(--ink-3)"
              fontSize="10"
              fontFamily="var(--font-mono)"
            >
              {s.sub}
            </text>
            <rect x={x + 1} y={s.y + 48} width={s.w - 2} height="13" fill="var(--surface-3)" />
            <rect
              x={x + 1}
              y={s.y + 48}
              width={meterW}
              height="13"
              fill={fill}
              style={{
                transformBox: "fill-box",
                transformOrigin: "left",
                animation: `sd-fill 900ms var(--ease-out) ${String(delay + 260)}ms both`,
              }}
            />
            {/* leader line and note */}
            <path
              d={`M${String(x + s.w + 8)} ${String(s.y + 31)} h22`}
              stroke="var(--ink-3)"
              strokeWidth="1"
            />
            <circle cx={x + s.w + 8} cy={s.y + 31} r="2" fill="var(--ink-3)" />
            <text
              x={x + s.w + 36}
              y={s.y + 35}
              fill={s.band === "high" ? "var(--band-high)" : "var(--ink-2)"}
              fontSize="12.5"
              fontWeight={s.band === "high" ? 700 : 500}
              className="tnum"
            >
              {s.note}
            </text>
          </g>
        );
      })}

      {/* "gives way first" callout on the db slab */}
      <g style={{ animation: "settle 500ms var(--ease-out) 1250ms both" }}>
        <circle
          cx={CX - 205 + 24}
          cy="318"
          r="8"
          fill="none"
          stroke="var(--band-high)"
          strokeWidth="1.5"
          style={{
            animation: "sd-ping 2.2s var(--ease-out) 1.6s infinite",
            transformBox: "fill-box",
            transformOrigin: "center",
          }}
        />
        <circle cx={CX - 205 + 24} cy="318" r="3" fill="var(--band-high)" />
        <path
          d={`M${String(CX - 205 + 18)} 324 L${String(CX - 205 - 6)} 340 H${String(CX - 205 - 60)}`}
          fill="none"
          stroke="var(--band-high)"
          strokeWidth="1.2"
        />
        <text
          x={CX - 205 - 62}
          y="344"
          fill="var(--band-high)"
          fontSize="11"
          fontWeight="700"
          textAnchor="end"
          letterSpacing="0.06em"
        >
          GIVES WAY FIRST
        </text>
      </g>

      {/* ground line and hatching */}
      <line x1="70" y1="352" x2="530" y2="352" stroke="var(--ink)" strokeWidth="2" />
      <rect x="70" y="353" width="460" height="12" fill="url(#sd-ground)" opacity="0.8" />

      {/* cost as a dimension line */}
      <g fontSize="11" fill="var(--ink-3)">
        <line x1="95" y1="396" x2="505" y2="396" stroke="var(--ink-3)" />
        <line x1="95" y1="388" x2="95" y2="404" stroke="var(--ink-3)" />
        <line x1="505" y1="388" x2="505" y2="404" stroke="var(--ink-3)" />
        <path d="M95 396 l8 -3 v6 Z M505 396 l-8 -3 v6 Z" fill="var(--ink-3)" />
        <rect x={CX - 62} y="384" width="124" height="24" rx="3" fill="var(--paper)" />
        <text
          x={CX}
          y="401"
          textAnchor="middle"
          fill="var(--ink)"
          fontWeight="700"
          fontSize="15"
          className="type-figure"
        >
          $897 / month
        </text>
        <text x={CX} y="430" textAnchor="middle">
          range $771 to $1,184 at 0.7× and 1.5× average use
        </text>
      </g>
    </svg>
  );
}
