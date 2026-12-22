import type { Source } from "@/lib/api/types";

const CLASS: Record<Source, string> = {
  code: "s-code",
  variable: "variable",
  default: "default",
  assumed: "assumed",
  hidden: "hidden",
  usage: "usage",
  override: "override",
  unknown: "unknown",
  derived: "derived",
};

/**
 * Where a value came from. Grey, told apart by a glyph and the printed word; only assumed and
 * hidden values take a muted amber.
 */
export function SourceBadge({ source, reason }: { source: Source; reason?: string | null }) {
  return (
    <span title={reason ?? undefined} className={`src ${CLASS[source]}`}>
      {source}
    </span>
  );
}
