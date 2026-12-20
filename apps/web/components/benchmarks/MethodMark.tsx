import type { BenchmarkMethod } from "@/lib/benchmarks/types";
import { METHOD_LABEL } from "@/lib/benchmarks/types";
import { cn } from "@/lib/cn";

/**
 * Drawing symbols for how a figure was obtained: a filled square for a vendor's document, a
 * survey mark for a public measurement, a delta for a derived formula and a diamond for the
 * project's own run. The label is always printed beside it, so the shape is never the only
 * signal.
 */
const COLOR: Record<BenchmarkMethod, string> = {
  vendor_documented: "var(--series-6)",
  measured_public: "var(--series-2)",
  derived: "var(--series-3)",
  user_measured: "var(--series-4)",
};

function Glyph({ method }: { method: BenchmarkMethod }) {
  switch (method) {
    case "vendor_documented":
      return <rect x="2.5" y="2.5" width="9" height="9" rx="1" fill="currentColor" />;
    case "measured_public":
      return (
        <>
          <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M7 1v12M1 7h12" stroke="currentColor" strokeWidth="1.2" />
        </>
      );
    case "derived":
      return (
        <path
          d="M7 2 12.2 11.5H1.8Z"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinejoin="round"
        />
      );
    case "user_measured":
      return <path d="M7 1.5 12.5 7 7 12.5 1.5 7Z" fill="currentColor" />;
  }
}

export function MethodMark({
  method,
  label = true,
  className,
}: {
  method: BenchmarkMethod;
  label?: boolean;
  className?: string;
}) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-caption text-ink-2", className)}>
      <svg
        aria-hidden
        viewBox="0 0 14 14"
        width="14"
        height="14"
        style={{ color: COLOR[method] }}
        className="shrink-0"
      >
        <Glyph method={method} />
      </svg>
      {label ? <span className="whitespace-nowrap">{METHOD_LABEL[method]}</span> : null}
    </span>
  );
}
