"use client";

import { GitBranch, GitCompare, Plus, Terminal } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { EmptyMark, QueryState } from "@/components/ui/QueryState";
import { PageHead } from "@/components/ui/PageHead";
import { Select } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { useBranches, useHistory, useHistoryChart } from "@/lib/api/hooks/history";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import type { ChartMetric } from "@/lib/api/types";
import { scanTitle } from "@/lib/history/format";
import { useSettle } from "@/lib/motion";
import { HistoryChart } from "./HistoryChart";
import { HistoryList } from "./HistoryList";
import { NewScanDialog } from "./NewScanDialog";

/** Every scan of a project, what it changed and what that did to the price and the load. */
export function HistoryScreen({
  org,
  slug,
  openNew = false,
  onBranch = "",
}: {
  org: string;
  slug: string;
  /** Opens the New scan dialog, from `?new=1`. */
  openNew?: boolean;
  /** The branch to show first; empty for all of them. */
  onBranch?: string;
}) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const p = project.data;
  const [branch, setBranch] = useState(onBranch);
  const [events, setEvents] = useState(true);
  const [metric, setMetric] = useState<ChartMetric>("price");
  const [picked, setPicked] = useState<number[]>([]);
  const [adding, setAdding] = useState(openNew);
  const list = useHistory(p?.id, branch, events);
  const chart = useHistoryChart(p?.id, metric);
  const load = useHistoryChart(p?.id, "load");
  const scans = useScans(p?.id);
  const branches = useBranches(p?.id);
  const rows = list.data?.pages.flatMap((x) => x.rows) ?? [];
  const known = branches.data ?? [];
  const isEmpty = list.isSuccess && rows.length === 0 && !branch;
  const single = !branch && rows.filter((r) => r.kind === "scan").length === 1;
  const canScan = p?.my_permissions.includes("scan.create") ?? false;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p), list.isSuccess]);

  const numbers = new Map((scans.data ?? []).map((s) => [s.number, s]));
  const hrefOf = (n: number): string => {
    const s = numbers.get(n);
    const parent = scans.data?.find((x) => x.id === s?.parents[0]);
    return parent
      ? `${base}/compare?from=${String(parent.number)}&to=${String(n)}`
      : `${base}/scans/${s?.id ?? ""}`;
  };
  // The chart knows scans by number; their titles are in the list.
  const drawn = useMemo(() => {
    const titles = new Map((scans.data ?? []).map((s) => [s.number, scanTitle(s)]));
    return chart.data
      ? {
          ...chart.data,
          points: chart.data.points.map((x) => ({
            ...x,
            title: x.title ?? (x.number === null ? null : (titles.get(x.number) ?? null)),
          })),
        }
      : undefined;
  }, [chart.data, scans.data]);
  const pick = useCallback((n: number) => {
    // A third pick replaces the older of the two.
    setPicked((all) => (all.includes(n) ? all.filter((x) => x !== n) : [...all.slice(-1), n]));
  }, []);
  const [a, b] = [...picked].sort((x, y) => x - y);

  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="History"
        lede={`Every scan of ${p?.name ?? slug}, what it changed and what that did to the price.`}
        actions={
          <>
            <Link className="btn no-underline" href={`${base}/agent`}>
              <Terminal aria-hidden size={14} /> Agent
            </Link>
            <Link className="btn no-underline" href={`${base}/branches`}>
              <GitBranch aria-hidden size={14} /> Branches
            </Link>
            {single || isEmpty ? null : (
              <Link className="btn no-underline" href={`${base}/compare`}>
                <GitCompare aria-hidden size={14} /> Compare
              </Link>
            )}
            {canScan ? (
              <Button
                variant="primary"
                onClick={() => {
                  setAdding(true);
                }}
              >
                <Plus aria-hidden size={14} /> New scan
              </Button>
            ) : null}
          </>
        }
      />
      <QueryState query={project.isError ? project : list} what="the history" rows={6}>
        {isEmpty ? (
          <section
            className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center"
            data-settle
          >
            <EmptyMark />
            <div className="min-w-0 flex-1">
              <h2 className="text-h3 font-semibold">No scans yet</h2>
              <p className="mt-1 max-w-[60ch] text-control text-ink-2">
                {canScan
                  ? "Upload a zip of your repository, or run stackweight scan in it. Each scan after the first shows what changed and why the price moved."
                  : "You have view access. Ask a maintainer for editor access to send the first scan."}
              </p>
            </div>
            {canScan ? (
              <Button
                variant="primary"
                onClick={() => {
                  setAdding(true);
                }}
              >
                Send the first scan
              </Button>
            ) : null}
          </section>
        ) : (
          <>
            {single ? null : (
              <HistoryChart
                chart={drawn}
                branches={known}
                metric={metric}
                onMetric={setMetric}
                hrefOf={hrefOf}
                loading={chart.isPending}
              />
            )}
            <section className="sheet mt-[18px]" aria-label="Scans" data-settle>
              <div className="hx-tools">
                <Select
                  compact
                  aria-label="Branch"
                  className="!w-auto font-medium"
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                  }}
                >
                  <option value="">All branches</option>
                  {known.map((x) => (
                    <option key={x.id}>{x.name}</option>
                  ))}
                </Select>
                <Switch
                  label="Price and load changes"
                  checked={events}
                  onChange={(on) => {
                    setEvents(on);
                  }}
                />
                {list.isPlaceholderData ? (
                  <span role="status" className="text-caption text-ink-3">
                    Updating
                  </span>
                ) : null}
              </div>
              {rows.length && p ? (
                <HistoryList
                  base={base}
                  project={p}
                  rows={rows}
                  branches={known}
                  scans={scans.data ?? []}
                  needs={load.data?.needs ?? null}
                  picked={picked}
                  onPick={pick}
                />
              ) : (
                <p className="px-5 py-8 text-control text-ink-2">
                  No scans on {branch} yet. Send one with <code>stackweight push</code> on that
                  branch, or with New scan.
                </p>
              )}
              {list.hasNextPage ? (
                <div className="border-t border-line p-3 text-center">
                  <Button
                    pending={list.isFetchingNextPage}
                    onClick={() => {
                      void list.fetchNextPage();
                    }}
                  >
                    Show older scans
                  </Button>
                </div>
              ) : null}
              {single ? (
                <p className="hx-foot">
                  The next scan shows here with what changed, why the price moved and what the
                  system then holds.
                </p>
              ) : null}
            </section>
            {picked.length ? (
              <div className="hx-bar" role="status">
                <span>
                  {b === undefined
                    ? `Scan #${String(a)} picked. Pick one more.`
                    : `Scan #${String(a)} and #${String(b)}`}
                </span>
                <span className="flex gap-1.5">
                  <button
                    type="button"
                    className="btn sm quiet"
                    onClick={() => {
                      setPicked([]);
                    }}
                  >
                    Clear
                  </button>
                  {b === undefined ? null : (
                    <Link
                      className="btn sm no-underline"
                      href={`${base}/compare?from=${String(a)}&to=${String(b)}`}
                    >
                      Compare them
                    </Link>
                  )}
                </span>
              </div>
            ) : null}
          </>
        )}
      </QueryState>
      {adding && p ? (
        <NewScanDialog
          base={base}
          project={p}
          branches={known}
          onClose={() => {
            setAdding(false);
          }}
        />
      ) : null}
    </main>
  );
}
