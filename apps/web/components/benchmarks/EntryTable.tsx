"use client";

import { ChevronRight, ExternalLink } from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";
import { capacityText, dateText, hostOf, scopeText } from "@/lib/benchmarks/format";
import { splitMatch, type BenchmarkEntry } from "@/lib/benchmarks/types";
import { cn } from "@/lib/cn";
import { dimensionName } from "@/lib/dimensions";
import { MethodMark } from "./MethodMark";

interface EntryTableProps {
  entries: BenchmarkEntry[];
  caption: string;
  /** Extra cell at the end of each row, for actions such as Remove. */
  trailing?: (entry: BenchmarkEntry) => ReactNode;
  /** A note under the row's configuration, such as which library entry it replaces. */
  note?: (entry: BenchmarkEntry) => ReactNode;
}

function Configuration({ entry }: { entry: BenchmarkEntry }) {
  const { provider, type, rest } = splitMatch(entry.match);
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <code className="truncate text-caption font-medium text-ink">{type ?? "any type"}</code>
      <span className="flex flex-wrap items-center gap-1">
        {provider ? (
          <span className="rounded-chip border border-line px-1 text-micro text-ink-2">
            {provider}
          </span>
        ) : null}
        {rest.map(([k, v]) => (
          <span
            key={k}
            className="rounded-chip bg-surface-3 px-1 font-mono text-micro text-ink-2"
            title={`${k} = ${String(v)}`}
          >
            {k}={String(v)}
          </span>
        ))}
      </span>
    </div>
  );
}

/** Benchmark entries as a dense table, each row opening its source, notes and conditions. */
export function EntryTable({ entries, caption, trailing, note }: EntryTableProps) {
  const [open, setOpen] = useState<string | null>(null);
  const cols = trailing ? 6 : 5;
  return (
    <div className="relative overflow-x-auto rounded-panel border border-line bg-surface">
      <table className="w-full min-w-[760px] border-collapse text-left">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-line text-micro text-ink-3">
            <th scope="col" className="w-[30%] px-4 py-2.5 font-medium">
              Configuration
            </th>
            <th scope="col" className="px-3 py-2.5 font-medium">
              Limit
            </th>
            <th scope="col" className="px-3 py-2.5 text-right font-medium">
              Capacity
            </th>
            <th scope="col" className="px-3 py-2.5 font-medium">
              Method
            </th>
            <th scope="col" className="w-[26%] px-3 py-2.5 font-medium">
              Source
            </th>
            {trailing ? (
              <th scope="col" className="px-3 py-2.5">
                <span className="sr-only">Actions</span>
              </th>
            ) : null}
          </tr>
        </thead>
        <tbody>
          {entries.map((e) => {
            const expanded = open === e.id;
            const detailsId = `entry-${e.id.replace(/[^a-z0-9]/gi, "-")}`;
            const host = hostOf(e.source.url);
            return (
              <Fragment key={e.id}>
                <tr
                  className={cn(
                    "border-t border-line align-top first:border-t-0",
                    expanded ? "bg-surface-2" : "hover:bg-surface-2",
                  )}
                >
                  <td className="px-4 py-3">
                    <div className="flex items-start gap-2">
                      <button
                        type="button"
                        aria-expanded={expanded}
                        aria-controls={detailsId}
                        aria-label={`${expanded ? "Hide" : "Show"} details of ${e.id}`}
                        onClick={() => {
                          setOpen(expanded ? null : e.id);
                        }}
                        className="-mt-px rounded-control p-[5px] text-ink-3 hover:bg-surface-3 hover:text-ink"
                      >
                        <ChevronRight
                          aria-hidden
                          size={14}
                          className={cn(
                            "transition-transform duration-[var(--dur-quick)]",
                            expanded && "rotate-90",
                          )}
                        />
                      </button>
                      <div className="min-w-0">
                        <Configuration entry={e} />
                        {note ? note(e) : null}
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-3">
                    <span className="text-caption text-ink-2">{dimensionName(e.dimension)}</span>
                  </td>
                  <td className="px-3 py-3 text-right">
                    <span className="type-figure block text-lead text-ink">{capacityText(e)}</span>
                    <span className="text-micro text-ink-3">{scopeText(e.scope)}</span>
                  </td>
                  <td className="px-3 py-3">
                    <MethodMark method={e.method} />
                  </td>
                  <td className="py-3 pr-4 pl-3">
                    {e.source.url ? (
                      <a
                        href={e.source.url}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="group inline-flex items-start gap-1 text-caption text-ink hover:text-ink"
                      >
                        <span className="line-clamp-2 underline decoration-line-strong underline-offset-2 group-hover:decoration-ink">
                          {e.source.title}
                        </span>
                        <ExternalLink aria-hidden size={12} className="mt-0.5 shrink-0" />
                        <span className="sr-only">(opens in a new tab)</span>
                      </a>
                    ) : (
                      <span className="text-caption text-ink">{e.source.title}</span>
                    )}
                    <span className="mt-0.5 block text-micro break-words text-ink-3">
                      {host ? `${host}, ` : ""}retrieved {dateText(e.source.retrieved)}
                    </span>
                  </td>
                  {trailing ? <td className="px-3 py-3 text-right">{trailing(e)}</td> : null}
                </tr>
                {expanded ? (
                  <tr id={detailsId} className="bg-surface-2">
                    <td colSpan={cols} className="px-4 pt-0 pb-4">
                      <dl className="ml-7 grid gap-x-6 gap-y-2 border-l-2 border-line-strong pl-4 text-caption sm:grid-cols-[max-content_1fr]">
                        <dt className="text-ink-3">Entry id</dt>
                        <dd>
                          <code className="text-ink">{e.id}</code>
                        </dd>
                        {e.formula ? (
                          <>
                            <dt className="text-ink-3">Formula</dt>
                            <dd>
                              <code className="text-ink">{e.formula}</code>
                            </dd>
                          </>
                        ) : null}
                        {e.conditions ? (
                          <>
                            <dt className="text-ink-3">Conditions</dt>
                            <dd className="max-w-[75ch] text-ink-2">{e.conditions}</dd>
                          </>
                        ) : null}
                        {e.notes ? (
                          <>
                            <dt className="text-ink-3">Notes</dt>
                            <dd className="max-w-[75ch] text-ink-2">{e.notes}</dd>
                          </>
                        ) : null}
                      </dl>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
