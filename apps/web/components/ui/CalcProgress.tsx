import { cn } from "@/lib/cn";
import { percentDone, progressText, type CalcProgress } from "@/lib/progress";

interface CalcProgressProps {
  /** The latest report; null while none has arrived (the bar is then indeterminate). */
  progress: CalcProgress | null | undefined;
  /** Accessible name of the bar, such as "Evaluation progress". */
  label: string;
  /** Words shown before any report arrives. */
  idle?: string;
  /** pill: a floating chip over the diagram; inline: a slim bar with text beside; block: full width. */
  variant?: "pill" | "inline" | "block";
  className?: string;
}

/**
 * How far a calculation has got: the step with its counts, the percentage and the time left
 * ("Load sweep: point 7 of 20, about 12 s left"). The bar is a real progressbar with
 * aria-valuenow, and indeterminate (no value) until the server reports a fraction. Width
 * changes ease with a CSS transition, which the reduced-motion rule turns off.
 */
export function CalcProgressView({
  progress,
  label,
  idle = "Calculating",
  variant = "inline",
  className,
}: CalcProgressProps) {
  const pct = percentDone(progress);
  const text = progress ? progressText(progress) : idle;
  const bar = (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      {...(pct === null ? {} : { "aria-valuenow": pct })}
      aria-valuetext={pct === null ? text : `${String(pct)}%, ${text}`}
      className={cn(
        "relative h-1 overflow-hidden rounded-full bg-surface-3 shadow-[inset_0_0_0_1px_var(--line)]",
        variant === "pill" ? "w-24" : variant === "inline" ? "w-20" : "w-full",
      )}
    >
      {pct === null ? (
        <span
          aria-hidden
          className="absolute inset-y-0 left-0 block w-1/3 animate-[sw-progress_1.1s_ease-in-out_infinite] bg-ink"
        />
      ) : (
        <span
          aria-hidden
          className="absolute inset-y-0 left-0 block bg-ink transition-[width] duration-[var(--dur-meter)] ease-out"
          style={{ width: `${String(pct)}%` }}
        />
      )}
    </div>
  );
  const words = (
    <span className="min-w-0 truncate">
      {text}
      {pct === null ? null : <span className="tnum text-ink-3"> · {pct}%</span>}
    </span>
  );
  if (variant === "block") {
    return (
      <div className={cn("flex flex-col gap-1.5 text-caption text-ink-2", className)}>
        {words}
        {bar}
      </div>
    );
  }
  return (
    <span
      className={cn(
        "inline-flex min-w-0 items-center gap-2 text-caption text-ink-2",
        variant === "pill" &&
          "rounded-full border border-line-2 bg-surface px-3 py-1 shadow-[var(--shadow-2)]",
        className,
      )}
    >
      {bar}
      {words}
    </span>
  );
}
