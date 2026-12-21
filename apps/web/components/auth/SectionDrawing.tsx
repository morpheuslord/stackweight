/**
 * The sign-in illustration: a stack drawn as a structural section. Each layer is a slab
 * with its load printed beside it; the overloaded slab is cross-hatched, as on the diagram.
 * Decorative: the same facts are not needed to sign in, so it is hidden from screen readers.
 */
const SLABS = [
  { y: 70, w: 250, label: "edge", note: "500 views/s", band: "low" },
  { y: 150, w: 330, label: "api ×3", note: "71% at peak", band: "mid" },
  { y: 238, w: 410, label: "db primary", note: "208% at peak", band: "high" },
] as const;

export function SectionDrawing() {
  return (
    <svg
      viewBox="-10 0 610 420"
      className="h-auto w-full max-w-[560px]"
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
          <rect width="2" height="6" fill="var(--band-mid)" />
        </pattern>
        <pattern id="sd-cross" width="6" height="6" patternUnits="userSpaceOnUse">
          <path
            d="M0 6 L6 0 M-1 1 L1 -1 M5 7 L7 5 M0 0 L6 6"
            stroke="var(--band-high)"
            strokeWidth="1.6"
          />
        </pattern>
        <marker
          id="sd-arrow"
          viewBox="0 0 8 8"
          refX="4"
          refY="7"
          markerWidth="8"
          markerHeight="8"
          orient="auto"
        >
          <path d="M0 0 L4 8 L8 0" fill="var(--ink-2)" />
        </marker>
      </defs>
      {[0, 1, 2, 3, 4].map((i) => (
        <line
          key={i}
          x1={150 + i * 60}
          y1="8"
          x2={150 + i * 60}
          y2="52"
          stroke="var(--ink-2)"
          strokeWidth="1.4"
          markerEnd="url(#sd-arrow)"
        />
      ))}
      <text x="150" y="20" fill="var(--ink-3)" fontSize="11" textAnchor="end" dx="-10">
        load from 1,000 users
      </text>
      {SLABS.map((s, i) => {
        const x = 280 - s.w / 2;
        const fill =
          s.band === "high"
            ? "url(#sd-cross)"
            : s.band === "mid"
              ? "url(#sd-hatch)"
              : "var(--band-low-weak)";
        return (
          <g
            key={s.label}
            style={{ animation: `settle 520ms var(--ease-out) ${String(120 + i * 140)}ms both` }}
          >
            <rect
              x={x}
              y={s.y}
              width={s.w}
              height="56"
              rx="3"
              fill="var(--surface)"
              stroke="var(--ink)"
              strokeWidth="1.4"
            />
            <rect x={x + 1} y={s.y + 40} width={s.w - 2} height="15" fill={fill} />
            <text
              x={x + 14}
              y={s.y + 27}
              fill="var(--ink)"
              fontSize="15"
              fontWeight="600"
              className="type-figure"
            >
              {s.label}
            </text>
            <line
              x1={x + s.w + 10}
              y1={s.y + 28}
              x2={x + s.w + 26}
              y2={s.y + 28}
              stroke="var(--ink-3)"
            />
            <text
              x={x + s.w + 30}
              y={s.y + 32}
              fill={s.band === "high" ? "var(--band-high)" : "var(--ink-2)"}
              fontSize="12"
              fontWeight={s.band === "high" ? 600 : 400}
            >
              {s.note}
            </text>
          </g>
        );
      })}
      <line x1="60" y1="316" x2="500" y2="316" stroke="var(--ink)" strokeWidth="2" />
      {Array.from({ length: 23 }, (_, i) => (
        <line key={i} x1={64 + i * 19} y1="318" x2={54 + i * 19} y2="330" stroke="var(--ink-3)" />
      ))}
      <g fontSize="11" fill="var(--ink-3)">
        <line x1="75" y1="354" x2="485" y2="354" stroke="var(--ink-3)" />
        <line x1="75" y1="348" x2="75" y2="360" stroke="var(--ink-3)" />
        <line x1="485" y1="348" x2="485" y2="360" stroke="var(--ink-3)" />
        <rect x="236" y="344" width="88" height="20" fill="var(--paper)" />
        <text x="280" y="358" textAnchor="middle" fill="var(--ink)" fontWeight="600" fontSize="13">
          $897 a month
        </text>
        <text x="280" y="388" textAnchor="middle">
          range $771 to $1,184 at 0.7× and 1.5× average use
        </text>
      </g>
    </svg>
  );
}
