import type { Source } from "@/lib/api/types";

const LABEL: Record<Source, string> = {
  code: "code",
  variable: "variable",
  default: "default",
  assumed: "assumed",
  hidden: "hidden",
  usage: "usage",
  override: "override",
  unknown: "unknown",
  derived: "derived",
};

/** Where a value came from. The word is always printed; the colour only repeats it. */
export function SourceBadge({ source, reason }: { source: Source; reason?: string | null }) {
  return (
    <span
      title={reason ?? undefined}
      className="inline-flex items-center rounded-chip border px-1.5 text-[10px] leading-4 font-semibold"
      style={{
        color: `var(--src-${source})`,
        borderColor: `color-mix(in srgb, var(--src-${source}) 45%, transparent)`,
        background: "var(--surface-2)",
        borderStyle: source === "unknown" || source === "assumed" ? "dashed" : "solid",
      }}
    >
      {LABEL[source]}
    </span>
  );
}
