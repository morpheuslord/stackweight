import type { Band } from "@/lib/lenses/types";
import { cn } from "@/lib/cn";

/** A small hatched square for a band, the same pattern the meters use. */
export function BandSwatch({ band, className }: { band: Band; className?: string }) {
  return (
    <span
      aria-hidden
      className={cn("inline-block size-3 shrink-0 rounded-[2px]", `hatch-${band}`, className)}
    />
  );
}
