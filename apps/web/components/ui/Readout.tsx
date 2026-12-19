import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

interface ReadoutProps {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: "default" | "high";
  className?: string;
}

/** An instrument readout: a short label, a condensed figure, one line of detail. */
export function Readout({ label, value, detail, tone = "default", className }: ReadoutProps) {
  return (
    <div className={cn("flex min-w-0 flex-col", className)}>
      <span className="text-caption text-ink-3">{label}</span>
      <span className={cn("type-figure text-h1", tone === "high" ? "text-band-high" : "text-ink")}>
        {value}
      </span>
      {detail ? <span className="mt-0.5 text-caption text-ink-2">{detail}</span> : null}
    </div>
  );
}
