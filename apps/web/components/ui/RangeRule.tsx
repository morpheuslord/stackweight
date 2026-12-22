import { money } from "@/lib/format";
import { cn } from "@/lib/cn";

interface RangeRuleProps {
  low: number;
  expected: number;
  high: number;
  className?: string;
  /** Hide the printed end values (when they are shown elsewhere). */
  bare?: boolean;
}

/**
 * The monthly range drawn as a dimension line: arrowheads and end ticks at the low and high
 * totals and a diamond at the expected total. The numbers are printed; the line only shows
 * proportion.
 */
export function RangeRule({ low, expected, high, className, bare = false }: RangeRuleProps) {
  const span = Math.max(1, high - low);
  const at = Math.min(100, Math.max(0, ((expected - low) / span) * 100));
  return (
    <span className={cn("block", className)}>
      <span aria-hidden className="rr block">
        <span className="line" />
        <span className="t l" />
        <span className="t r" />
        <span className="arrow-l" />
        <span className="arrow-r" />
        <span className="mark" style={{ left: `${String(at)}%` }} />
      </span>
      {bare ? null : (
        <span className="rr-labels">
          <span>{money(low)}</span>
          <span className="sr-only"> to </span>
          <span>{money(high)}</span>
        </span>
      )}
    </span>
  );
}
