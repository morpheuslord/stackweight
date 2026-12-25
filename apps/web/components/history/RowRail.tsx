import type { RailRow } from "@/lib/history/rail";

const LANE = 18;
const FIRST = 20;
/** The dot sits beside a scan's title. */
const DOT = 24;
const x = (lane: number) => FIRST + lane * LANE;

/** Width of the column that holds this many lanes. */
export const railWidth = (lanes: number): number => FIRST + (lanes - 1) * LANE + 22;

const stroke = (lane: number) => ({
  stroke: lane === 0 ? "var(--ink)" : "var(--line-strong)",
  strokeWidth: 2,
});

/**
 * One row's part of the branch lines. Lines run past the row's end and are cut off there, so
 * the row's height never has to be known.
 */
export function RowRail({
  row,
  live = false,
  title,
}: {
  row: RailRow;
  live?: boolean;
  title?: string;
}) {
  const cx = x(row.lane);
  const event = row.kind === "event";
  // An event is a short row with its dot halfway down.
  const cy = event ? "50%" : DOT;
  const isMain = row.lane === 0;
  return (
    <span className="hx-rail" aria-hidden title={title}>
      <svg>
        {row.through.map((l) => (
          <line key={l} x1={x(l)} x2={x(l)} y1={0} y2="100%" {...stroke(l)} />
        ))}
        {row.forks.map((l) => (
          <path
            key={`f${String(l)}`}
            d={`M${String(x(l))} 0C${String(x(l))} ${String(DOT - 6)} ${String(cx)} ${String(DOT - 16)} ${String(cx)} ${String(DOT)}`}
            fill="none"
            {...stroke(l)}
          />
        ))}
        {row.merges.map((l) => (
          <g key={`m${String(l)}`}>
            <path
              d={`M${String(cx)} ${String(DOT)}C${String(cx)} ${String(DOT + 20)} ${String(x(l))} ${String(DOT + 6)} ${String(x(l))} ${String(DOT + 28)}`}
              fill="none"
              {...stroke(l)}
            />
            <line x1={x(l)} x2={x(l)} y1={DOT + 28} y2="100%" {...stroke(l)} />
          </g>
        ))}
        {row.up ? <line x1={cx} x2={cx} y1={0} y2={cy} {...stroke(row.lane)} /> : null}
        {row.down ? <line x1={cx} x2={cx} y1={cy} y2="100%" {...stroke(row.lane)} /> : null}
        {event ? (
          <circle
            cx={cx}
            cy={cy}
            r={4}
            fill="var(--surface-2)"
            stroke="var(--ink-3)"
            strokeWidth={1.5}
          />
        ) : (
          <>
            <circle
              cx={cx}
              cy={cy}
              r={row.kind === "merge" ? 7 : 5.5}
              fill={isMain ? "var(--ink)" : "var(--surface)"}
              stroke="var(--ink)"
              strokeWidth={2}
            />
            {row.kind === "merge" ? (
              <circle cx={cx} cy={cy} r={3} fill="var(--surface)" stroke="none" />
            ) : null}
            {live ? (
              <circle cx={cx} cy={cy} r={9.5} fill="none" stroke="var(--ink)" strokeWidth={1.25} />
            ) : null}
          </>
        )}
      </svg>
    </span>
  );
}
