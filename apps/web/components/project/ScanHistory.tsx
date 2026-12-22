"use client";

import { ArrowDown, ArrowUp, Bot, CircleAlert, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import type { ScanSummary } from "@/lib/api/types";
import { money, percent } from "@/lib/format";

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

type Source = "all" | "agent" | "upload";

/** Scans newest first, with the monthly change from the scan before each one. */
export function ScanHistory({
  base,
  scans,
  baselineId,
  filter = true,
}: {
  base: string;
  scans: ScanSummary[];
  /** The scan the project's baseline figures come from. */
  baselineId?: string | undefined;
  filter?: boolean;
}) {
  const [source, setSource] = useState<Source>("all");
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
            </tr>
          </thead>
          <tbody>
            {shown.map((s) => {
              const i = scans.indexOf(s);
              const prev = scans.slice(i + 1).find((x) => x.status === "done");
              const delta =
                s.monthly !== null && prev?.monthly !== null && prev?.monthly !== undefined
                  ? s.monthly - prev.monthly
                  : null;
              const busy =
                s.status === "queued" || s.status === "parsing" || s.status === "evaluating";
              return (
                <tr key={s.id} className="[&>td]:!h-[60px]">
                  <th scope="row" className="!h-[60px] text-left font-normal">
                    {s.status === "done" ? (
                      <Link
                        href={`${base}/scans/${s.id}`}
                        aria-label={String(s.number)}
                        className="font-semibold text-ink no-underline hover:underline"
                      >
                        Scan <span className="fig">#{s.number}</span>
                      </Link>
                    ) : (
                      <span className="font-semibold text-ink-2">
                        Scan <span className="fig">#{s.number}</span>
                      </span>
                    )}
                    <span className="mono block text-[11.5px] text-ink-3">
                      {s.stack_kind}
                      {s.id === baselineId ? (
                        <>
                          {" · "}
                          <span className="font-medium text-ink">baseline</span>
                        </>
                      ) : null}
                    </span>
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
                        <span className="fig font-semibold">{money(s.monthly)}</span>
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
                          <span>
                            <span className="block">{s.first_bottleneck.label}</span>
                            <span className="block text-caption text-ink-3">
                              at {s.first_bottleneck.at}
                            </span>
                          </span>
                        ) : (
                          <span className="text-ink-3">n/a</span>
                        )}
                      </td>
                    </>
                  )}
                  <td className="whitespace-nowrap text-ink-2">{when(s.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
