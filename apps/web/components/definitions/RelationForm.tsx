"use client";

import { Panel } from "@/components/ui/Panel";
import { relationDetails, type RelationDef } from "@/lib/definitions/yamlDoc";

interface RelationFormProps {
  relations: RelationDef[];
  targets: string[];
  /** Null in a project without a scan. */
  scanLabel: string | null;
  onTarget: (index: number, target: string) => void;
}

/** Which resource handles each operation. The picker lists resources from the latest scan. */
export function RelationForm({ relations, targets, scanLabel, onTarget }: RelationFormProps) {
  return (
    <Panel
      ruled
      title="Relations"
      description={
        scanLabel === null
          ? "Targets are checked against the first scan, once there is one."
          : `Targets come from ${scanLabel}.`
      }
    >
      <ul className="flex flex-col">
        {relations.map((r) => {
          const missing = scanLabel !== null && r.target !== null && !targets.includes(r.target);
          const extra = relationDetails(r.extra).join("; ");
          return (
            <li
              key={r.index}
              className="flex flex-wrap items-center gap-2 border-t border-line py-2 first:border-t-0"
            >
              <span className="w-[140px] font-mono text-caption text-ink">{r.op}</span>
              <span className="text-caption text-ink-3">
                {r.target === null && r.targetText === null && r.viaText !== null ? "via" : "to"}
              </span>
              {r.target !== null ? (
                <select
                  aria-label={`Target of ${r.op}`}
                  aria-invalid={missing || undefined}
                  value={r.target}
                  onChange={(e) => {
                    onTarget(r.index, e.target.value);
                  }}
                  className="h-8 max-w-[260px] rounded-control border border-line-strong bg-surface px-2 font-mono text-micro aria-[invalid=true]:border-band-mid aria-[invalid=true]:bg-band-mid-weak"
                >
                  {!targets.includes(r.target) ? (
                    <option value={r.target}>{r.target}</option>
                  ) : null}
                  {targets.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              ) : (
                <span className="font-mono text-micro text-ink">
                  {r.targetText ?? r.viaText ?? "no target set"}
                  {r.targetText !== null && r.viaText !== null ? ` via ${r.viaText}` : ""}
                </span>
              )}
              {missing ? (
                <span className="text-caption font-medium text-band-mid">
                  matches nothing in the scan
                </span>
              ) : null}
              {extra ? <span className="text-caption text-ink-3">{extra}</span> : null}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
