import type { Band, BarSegment } from "@/lib/lenses/types";
import { cn } from "@/lib/cn";

interface MeterProps {
  /** 0..1 fills the track; above 1 fills it and shows an overflow notch. */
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
}

/**
 * The gauge used across the app. Bands are told apart three ways: colour, the hatch
 * (solid, single, cross) and the printed percentage.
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
          "relative h-[7px] flex-1 overflow-hidden rounded-[2px] bg-surface-3",
          muted && "opacity-40 grayscale",
        )}
      >
        {segments?.length ? (
          <div className="flex h-full" style={{ width }}>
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
            className={cn(
              "h-full transition-[width] duration-[var(--dur-meter)] ease-[var(--ease-out)]",
              band ? `hatch-${band}` : "bg-ink-3",
            )}
            style={{ width }}
          />
        )}
        {ticks && band ? (
          <>
            <span aria-hidden className="absolute inset-y-0 left-[60%] w-px bg-surface" />
            <span aria-hidden className="absolute inset-y-0 left-[90%] w-px bg-surface" />
          </>
        ) : null}
        {value > 1 ? (
          <span aria-hidden className="absolute inset-y-0 right-0 w-[3px] bg-ink" />
        ) : null}
      </div>
      <span
        className={cn(
          "type-figure min-w-[3.2ch] text-right text-caption",
          band === "high" ? "text-band-high" : band === "mid" ? "text-band-mid" : "text-ink-2",
        )}
      >
        {label}
      </span>
    </div>
  );
}
