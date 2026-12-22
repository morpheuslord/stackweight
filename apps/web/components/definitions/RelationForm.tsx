"use client";

import { Panel } from "@/components/ui/Panel";
import type { RelationDef } from "@/lib/definitions/yamlDoc";

interface RelationFormProps {
  relations: RelationDef[];
  targets: string[];
  scanLabel: string;
  onTarget: (index: number, target: string) => void;
}

/** Which resource handles each operation. The picker lists resources from the latest scan. */
export function RelationForm({ relations, targets, scanLabel, onTarget }: RelationFormProps) {
  return (
    <Panel ruled title="Relations" description={`Targets come from ${scanLabel}.`}>
      <ul className="flex flex-col">
        {relations.map((r) => {
          const missing = r.target !== null && !targets.includes(r.target);
          const extra = Object.entries(r.extra)
            .map(([k, v]) => `${k} ${typeof v === "string" ? v : JSON.stringify(v)}`)
            .join(", ");
          return (
            <li
              key={r.index}
              className="flex flex-wrap items-center gap-2 border-t border-line py-2 first:border-t-0"
            >
              <span className="w-[140px] font-mono text-caption text-ink">{r.op}</span>
              <span className="text-caption text-ink-3">{r.via ? "via" : "to"}</span>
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
                  {missing ? <option value={r.target}>{r.target}</option> : null}
                  {targets.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              ) : (
                <code className="text-micro text-ink">{r.via}</code>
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
