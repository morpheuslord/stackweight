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

/** What each word means, for whoever points at it. */
const MEANS: Record<Source, string> = {
  code: "Written in the code",
  variable: "Set by a variable",
  default: "Not set: the default of the variable or of the provider",
  assumed: "Assumed, because the code does not say",
  hidden: "A charge that the code does not name",
  usage: "A usage figure",
  override: "Changed in this scenario",
  unknown: "Not known",
  derived: "Worked out from other values",
};

/**
 * Where a value came from. Grey, told apart by a glyph and the printed word; only assumed and
 * hidden values take a muted amber.
 */
export function SourceBadge({ source, reason }: { source: Source; reason?: string | null }) {
  return (
    <span title={reason ?? MEANS[source]} className={`src ${CLASS[source]}`}>
      {source}
    </span>
  );
}
