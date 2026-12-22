/** Coverage ring. The percentage is printed in the centre; the ring only repeats it. */
export function Ring({
  value,
  size = 40,
  label,
  showValue = true,
}: {
  value: number;
  size?: number;
  label: string;
  showValue?: boolean;
}) {
  const stroke = Math.max(3, Math.round(size / 11));
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const v = Math.min(1, Math.max(0, value));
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
        stroke="var(--line-2)"
        strokeWidth={stroke}
      />
      <circle
        cx={size / 2}
        cy={size / 2}
        r={r}
        fill="none"
        stroke="var(--ink)"
        strokeWidth={stroke}
        strokeLinecap="butt"
        strokeDasharray={`${String(c * v)} ${String(c)}`}
        transform={`rotate(-90 ${String(size / 2)} ${String(size / 2)})`}
      />
      {showValue ? (
        <text
          x="50%"
          y="50%"
          dominantBaseline="central"
          textAnchor="middle"
          className="type-figure"
          fontSize={size * 0.24}
          fill="var(--ink)"
        >
          {Math.round(v * 100)}%
        </text>
      ) : null}
    </svg>
  );
}
