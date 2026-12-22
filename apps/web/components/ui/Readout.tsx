import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

interface ReadoutProps {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  detail?: ReactNode;
  tone?: "default" | "high";
  size?: "md" | "lg";
  className?: string;
}

/** An instrument readout: a short label, a condensed figure, one line of detail. */
export function Readout({
  label,
  value,
  unit,
  detail,
  tone = "default",
  size = "md",
  className,
}: ReadoutProps) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <span className="readout-k">{label}</span>
      <span
        className={cn(
          "readout-v",
          size === "lg" && "text-hero",
          tone === "high" ? "text-band-high" : "text-ink",
        )}
      >
        {value}
        {unit ? <small>{unit}</small> : null}
      </span>
      {detail ? <span className="text-caption text-ink-3">{detail}</span> : null}
    </div>
  );
}
