/** Coverage ring. The percentage is printed in the centre; the ring only repeats it. */
export function Ring({ value, size = 40, label }: { value: number; size?: number; label: string }) {
  const r = (size - 6) / 2;
  const c = 2 * Math.PI * r;
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${String(size)} ${String(size)}`}
      role="img"
      aria-label={label}
    >
      <circle
        cx={size / 2}
        cy={size / 2}
        r={r}
        fill="none"
        stroke="var(--surface-3)"
        strokeWidth="4"
      />
      <circle
        cx={size / 2}
        cy={size / 2}
        r={r}
        fill="none"
        stroke="var(--accent)"
        strokeWidth="4"
        strokeLinecap="butt"
        strokeDasharray={`${String(c * value)} ${String(c)}`}
        transform={`rotate(-90 ${String(size / 2)} ${String(size / 2)})`}
      />
      <text
        x="50%"
        y="50%"
        dominantBaseline="central"
        textAnchor="middle"
        className="type-figure"
        fontSize={size * 0.3}
        fill="var(--ink)"
      >
        {Math.round(value * 100)}
      </text>
    </svg>
  );
}
