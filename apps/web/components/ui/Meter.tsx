import type { Band, BarSegment } from "@/lib/lenses/types";
import { cn } from "@/lib/cn";

interface MeterProps {
  /** 0..1 fills the track; above 1 fills it and shows a red overflow tick. */
  value: number;
  band?: Band | undefined;
  segments?: BarSegment[] | undefined;
  label: string;
  /** Accessible name, for example "db primary utilisation at peak". */
  name: string;
  className?: string;
  ticks?: boolean;
  /** Recede the bar (not the printed figure), for faded diagram nodes. */
  muted?: boolean;
  /** Track height in px (8 by default; diagram nodes use 6). */
  thickness?: number;
  /** Classes for the printed figure (diagram nodes print it smaller). */
  labelClassName?: string;
}

/**
 * The gauge used across the app. A band is told apart three ways: colour, pattern (solid
 * under 60%, a hatch from 60 to 90%, a cross-hatch over 90%) and the printed percentage.
 * Ticks mark 60% and 90%; a red tick past the end marks overflow.
 */
export function Meter({
  value,
  band,
  segments,
  label,
  name,
  className,
  ticks = true,
  muted = false,
  thickness = 8,
  labelClassName,
}: MeterProps) {
  const width = `${String(Math.min(1, Math.max(0, value)) * 100)}%`;
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div
        role="meter"
        aria-label={name}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(Math.min(value, 1) * 100)}
        aria-valuetext={label}
        className={cn(
          "relative flex-1 rounded-[2px] bg-surface-3 shadow-[inset_0_0_0_1px_var(--line)]",
          muted && "opacity-45 grayscale",
        )}
        style={{ height: thickness }}
      >
        {segments?.length ? (
          <div className="flex h-full overflow-hidden rounded-[2px]" style={{ width }}>
            {segments.map((s) => (
              <span
                key={s.key}
                style={{ width: `${String(s.share * 100)}%`, background: s.color }}
                className="h-full"
              />
            ))}
          </div>
        ) : (
          <div
            data-meter-fill
            className={cn(
              "absolute inset-y-0 left-0 rounded-[2px] transition-[width] duration-[var(--dur-meter)] ease-[var(--ease-out)]",
              band ? `hatch-${band}` : "bg-ink-3",
            )}
            style={{ width }}
          />
        )}
        {ticks ? (
          <>
            <span
              aria-hidden
              className="absolute -inset-y-0.5 left-[60%] w-px bg-line-strong opacity-50"
            />
            <span
              aria-hidden
              className="absolute -inset-y-0.5 left-[90%] w-px bg-line-strong opacity-50"
            />
          </>
        ) : null}
        {value > 1 ? (
          <span aria-hidden className="absolute -inset-y-[3px] -right-1 w-[2px] bg-band-high" />
        ) : null}
      </div>
      <span
        className={cn(
          "type-figure min-w-[38px] text-right text-control",
          band ? `t-${band}` : "text-ink-2",
          labelClassName,
        )}
      >
        {label}
      </span>
    </div>
  );
}
