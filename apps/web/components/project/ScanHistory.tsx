"use client";

import { ArrowDown, ArrowUp, Bot, CircleAlert, GitCompare, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { bottleneckBand } from "@/components/projects/ProjectTable";
import { BandSwatch } from "@/components/ui/BandSwatch";
import type { Project, ScanSummary } from "@/lib/api/types";
import { costTotal, money, percent } from "@/lib/format";
import { STACK_KIND_LABELS } from "@/lib/stack-kinds";
import { ScanMenu } from "./ScanActions";
import { CompareScansDialog } from "./CompareScans";

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

type Source = "all" | "agent" | "upload";

/**
 * The first bottleneck of a scan: its band swatch (pattern and colour) with the printed
 * percentage, its name and where it saturates. Without a known utilisation, no swatch.
 */
export function BottleneckCell({
  bottleneck,
}: {
  bottleneck: NonNullable<ScanSummary["first_bottleneck"]>;
}) {
  const util = bottleneck.util;
  const known = util !== undefined;
  const band = known ? bottleneckBand(util) : null;
  return (
    <span className="flex items-start gap-2.5">
      {band ? <BandSwatch band={band} className="mt-[3px] size-3 flex-none" /> : null}
      <span className="min-w-0">
        <span className="flex items-baseline gap-2">
          <span className="truncate">{bottleneck.label}</span>
          {known ? (
            <span className={`fig text-caption font-semibold t-${band ?? "high"}`}>
              {util === null ? "unbounded" : percent(util)}
            </span>
          ) : null}
        </span>
        <span className="block text-caption text-ink-3">at {bottleneck.at}</span>
      </span>
    </span>
  );
}

/** Scans newest first, with the monthly change from the scan before each one. */
export function ScanHistory({
  base,
  scans,
  baselineId,
  filter = true,
  project,
  compareId,
}: {
  base: string;
  scans: ScanSummary[];
  /** The scan the project's baseline figures come from. */
  baselineId?: string | undefined;
  filter?: boolean;
  /** With the project, each row gets its menu (rename, edit files, delete). */
  project?: Project | undefined;
  /** A revision to compare with its parent when the table opens. */
  compareId?: string | null | undefined;
}) {
  const [source, setSource] = useState<Source>("all");
  const [comparing, setComparing] = useState<string | null>(compareId ?? null);
  const compared = scans.find((s) => s.id === comparing);
  const comparedParent = compared ? scans.find((s) => s.id === compared.parent_id) : undefined;
  const shown = scans.filter((s) => source === "all" || s.source === source);
  return (
    <section aria-labelledby="scans-heading" className="sheet overflow-hidden" data-settle>
      <header className="flex flex-wrap items-center gap-3 border-b border-line px-[18px] py-3">
        <h2 id="scans-heading" className="text-h3 font-semibold">
          Scans
        </h2>
        <span className="text-caption text-ink-3">
          {scans.length} {scans.length === 1 ? "scan" : "scans"}, newest first
        </span>
        <span className="flex-1" />
        {filter ? (
          <div className="seg sm" role="group" aria-label="Source">
            {(
              [
                ["all", "All"],
                ["agent", "Agent"],
                ["upload", "Upload"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                aria-pressed={source === id}
                onClick={() => {
                  setSource(id);
                }}
              >
                {label}
              </button>
            ))}
          </div>
        ) : null}
      </header>
      <div className="overflow-x-auto">
        <table className="sw-table compact min-w-[860px]">
          <caption className="sr-only">Scan history</caption>
          <thead>
            <tr>
              <th scope="col">Scan</th>
              <th scope="col">From</th>
              <th scope="col" className="num">
                Resources
              </th>
              <th scope="col" className="num">
                Monthly
              </th>
              <th scope="col" className="num">
                Coverage
              </th>
              <th scope="col">First bottleneck</th>
              <th scope="col">When</th>
              {project ? (
                <th scope="col" className="w-10">
                  <span className="sr-only">Actions</span>
                </th>
              ) : null}
            </tr>
          </thead>
          <tbody>
            {shown.map((s) => {
              const i = scans.indexOf(s);
              const prev = scans.slice(i + 1).find((x) => x.status === "done");
              const total = costTotal(s.monthly, s.unpriced);
              // Only a known total on both sides gives a change; "Unknown" has none.
              const known = (x: ScanSummary | undefined): x is ScanSummary & { monthly: number } =>
                x !== undefined &&
                x.monthly !== null &&
                costTotal(x.monthly, x.unpriced).text !== "Unknown";
              const delta = known(s) && known(prev) ? s.monthly - prev.monthly : null;
              const busy =
                s.status === "queued" || s.status === "parsing" || s.status === "evaluating";
              return (
                <tr key={s.id} className="[&>td]:!h-[60px]">
                  <th scope="row" className="!h-[60px] text-left font-normal">
                    {s.status === "done" ? (
                      <Link
                        href={`${base}/scans/${s.id}`}
                        aria-label={s.label}
                        className="font-semibold text-ink no-underline hover:underline"
                      >
                        <ScanName scan={s} />
                      </Link>
                    ) : (
                      <span className="font-semibold text-ink-2">
                        <ScanName scan={s} />
                      </span>
                    )}
                    <span className="mono block text-[11.5px] text-ink-3">
                      {s.name ? `#${String(s.number)} · ` : ""}
                      {STACK_KIND_LABELS[s.stack_kind]}
                      {s.id === baselineId ? (
                        <>
                          {" · "}
                          <span className="font-medium text-ink">baseline</span>
                        </>
                      ) : null}
                    </span>
                    {s.parent_id ? (
                      <ParentNote
                        scan={s}
                        parent={scans.find((x) => x.id === s.parent_id)}
                        onCompare={() => {
                          setComparing(s.id);
                        }}
                      />
                    ) : null}
                  </th>
                  <td>
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                      {s.source === "agent" ? (
                        <Bot aria-label="Agent" size={13} />
                      ) : (
                        <Upload aria-label="Upload" size={13} />
                      )}
                      {s.created_by}
                    </span>
                  </td>
                  {busy ? (
                    <td colSpan={4}>
                      <span className="text-control font-medium capitalize">{s.status}</span>
                      <span className="ml-2 text-caption text-ink-3">
                        The figures appear when the scan is evaluated.
                      </span>
                      <span
                        aria-hidden
                        className="mt-1.5 block h-[3px] w-full overflow-hidden rounded bg-line"
                      >
                        <span className="block h-full w-2/5 animate-pulse bg-ink" />
                      </span>
                    </td>
                  ) : s.status === "failed" ? (
                    <td colSpan={4}>
                      <span className="inline-flex items-start gap-2 text-control">
                        <CircleAlert
                          aria-hidden
                          size={14}
                          className="mt-0.5 flex-none text-error"
                        />
                        <span>
                          <span className="font-semibold text-error">Failed.</span>{" "}
                          {s.error ?? "The scan could not be read."}
                        </span>
                      </span>
                    </td>
                  ) : (
                    <>
                      <td className="num fig">{s.resource_count ?? "n/a"}</td>
                      <td className="num">
                        <span className="fig font-semibold">{total.text}</span>
                        {total.note ? (
                          <span className="block text-caption text-ink-3">{total.note}</span>
                        ) : null}
                        {delta !== null && Math.abs(delta) >= 1 ? (
                          <span
                            className={`fig flex items-center justify-end gap-0.5 text-caption font-semibold ${delta > 0 ? "up" : "down"}`}
                          >
                            {delta > 0 ? (
                              <ArrowUp aria-label="up" size={11} strokeWidth={2.4} />
                            ) : (
                              <ArrowDown aria-label="down" size={11} strokeWidth={2.4} />
                            )}
                            {money(Math.abs(delta))}
                          </span>
                        ) : null}
                      </td>
                      <td className="num fig">
                        {s.coverage === null ? "n/a" : percent(s.coverage)}
                      </td>
                      <td>
                        {s.first_bottleneck ? (
                          <BottleneckCell bottleneck={s.first_bottleneck} />
                        ) : (
                          <span className="text-ink-3">n/a</span>
                        )}
                      </td>
                    </>
                  )}
                  <td className="whitespace-nowrap text-ink-2">{when(s.created_at)}</td>
                  {project ? (
                    <td className="text-right">
                      <ScanMenu base={base} project={project} scan={s} scans={scans} compact />
                    </td>
                  ) : null}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {compared && comparedParent ? (
        <CompareScansDialog
          base={base}
          scan={compared}
          parent={comparedParent}
          onClose={() => {
            setComparing(null);
          }}
        />
      ) : null}
    </section>
  );
}

/** The scan's name, or "Scan #14" with the number in figures. */
function ScanName({ scan }: { scan: ScanSummary }) {
  return scan.name ? (
    <span className="block max-w-[28ch] truncate">{scan.name}</span>
  ) : (
    <>
      Scan <span className="fig">#{scan.number}</span>
    </>
  );
}

/** "Edited from Scan #3" with a button comparing the two, while the parent still exists. */
function ParentNote({
  scan,
  parent,
  onCompare,
}: {
  scan: ScanSummary;
  parent: ScanSummary | undefined;
  onCompare: () => void;
}) {
  if (!parent) return null;
  return (
    <span className="mt-0.5 flex items-center gap-1.5 text-caption text-ink-3">
      Edited from {parent.label}
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded-[3px] font-medium text-ink underline-offset-2 hover:underline"
        aria-label={`Compare ${scan.label} with ${parent.label}`}
        onClick={onCompare}
      >
        <GitCompare aria-hidden size={12} /> Compare
      </button>
    </span>
  );
}
