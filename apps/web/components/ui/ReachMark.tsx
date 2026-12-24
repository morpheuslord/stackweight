import type { ReachLevel } from "@/lib/api/types";
import { cn } from "@/lib/cn";

const WALL: Partial<Record<ReachLevel, string>> = {
  cloudflare: "M8,1V4M8,8V11",
  cloudfront: "M8,1V4M8,8V11",
  addresses: "M8,1V3M8,5V7M8,9V11",
  network: "M8,1V11",
  closed: "M8,1V11",
};

/**
 * How far in the outside gets, as a small drawing: an arrow with no wall (anyone), through a
 * gap in one (an edge network or named addresses), stopped at it (the private network), or a
 * wall alone (nobody). Always beside its word, so the shape is never the only cue.
 */
export function ReachMark({ level, className }: { level: ReachLevel; className?: string }) {
  if (level === "unknown")
    return (
      <span
        aria-hidden
        className={cn("inline-block w-4 text-center font-mono text-[10px] text-ink-3", className)}
      >
        ?
      </span>
    );
  const wall = WALL[level];
  const through = level !== "network" && level !== "closed";
  return (
    <svg
      width="16"
      height="12"
      viewBox="0 0 16 12"
      aria-hidden
      className={cn("shrink-0", className)}
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
    >
      {wall ? <path d={wall} strokeWidth={level === "closed" ? 2.4 : 1.5} /> : null}
      {level === "closed" ? null : (
        <path
          d={through ? "M1,6H14M11,3L14,6L11,9" : "M1,6H5M3,4L5,6L3,8"}
          strokeWidth="1.25"
          strokeLinejoin="round"
        />
      )}
    </svg>
  );
}
