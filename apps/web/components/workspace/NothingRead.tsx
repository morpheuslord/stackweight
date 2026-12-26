import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import type { LeftOut } from "@/lib/api/types";
import { plural } from "@/lib/summary/text";

/** Most reasons the note names; the coverage list has them all. */
const TOP = 4;

/** Stands where the map would be when nothing in a scan's files could be read, and says why. */
export function NothingRead({
  parts,
  coverageHref,
  onOpenCoverage,
}: {
  parts: LeftOut[];
  /** The Coverage page, which is about the project's newest scan; null for an older one. */
  coverageHref: string | null;
  /** Opens this scan's own coverage list. */
  onOpenCoverage: () => void;
}) {
  return (
    <div className="canvas-grid grid min-h-0 flex-1 place-items-center overflow-y-auto p-6">
      <div className="w-full max-w-[460px] rounded-node border border-line-2 bg-surface px-5 py-4 shadow-[var(--shadow-1)]">
        <h2 className="flex items-center gap-2 text-[13px] font-semibold text-ink">
          <TriangleAlert aria-hidden size={15} className="shrink-0 text-warn" />
          Nothing in these files could be read
        </h2>
        <p className="mt-1 text-caption text-ink-2">
          So there is no map to draw, and the price is not known.
        </p>
        <ul className="mt-3 divide-y divide-line border-y border-line">
          {parts.slice(0, TOP).map((x) => (
            <li key={`${x.what} ${x.file ?? ""} ${String(x.line)}`} className="py-2">
              <p className="text-caption break-words text-ink">
                {x.reason.charAt(0).toUpperCase() + x.reason.slice(1)}
              </p>
              <p className="mt-0.5 font-mono text-[11px] break-all text-ink-3">
                {x.file ? `${x.file}${x.line ? `:${String(x.line)}` : ""}` : x.what}
              </p>
            </li>
          ))}
        </ul>
        {parts.length > TOP ? (
          <p className="mt-2 text-caption text-ink-2">
            And {plural(parts.length - TOP, "more reason")}.
          </p>
        ) : null}
        <p className="mt-3 text-caption">
          {coverageHref ? (
            <Link href={coverageHref} className="link">
              See it on the Coverage page
            </Link>
          ) : (
            <button type="button" className="link" onClick={onOpenCoverage}>
              Open the coverage list
            </button>
          )}
        </p>
      </div>
    </div>
  );
}
