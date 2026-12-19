import { money } from "@/lib/format";

interface RangeRuleProps {
  low: number;
  expected: number;
  high: number;
  className?: string;
}

/**
 * The monthly range drawn as a dimension line: end ticks at the low and high totals and a
 * marker at the expected total. The numbers are printed; the line only shows proportion.
 */
export function RangeRule({ low, expected, high, className }: RangeRuleProps) {
  const span = Math.max(1, high - low);
  const at = Math.min(100, Math.max(0, ((expected - low) / span) * 100));
  return (
    <span className={className}>
      <span aria-hidden className="relative mt-1 block h-2 w-full">
        <span className="absolute top-1/2 right-0 left-0 h-px bg-ink-3" />
        <span className="absolute top-0 left-0 h-full w-px bg-ink-3" />
        <span className="absolute top-0 right-0 h-full w-px bg-ink-3" />
        <span
          className="absolute top-[1px] size-1.5 -translate-x-1/2 rotate-45 bg-ink"
          style={{ left: `${String(at)}%` }}
        />
      </span>
      <span className="tnum mt-0.5 flex justify-between text-micro text-ink-3">
        <span>{money(low)}</span>
        <span className="sr-only"> to </span>
        <span>{money(high)}</span>
      </span>
    </span>
  );
}
