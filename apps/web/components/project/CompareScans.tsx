"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import Link from "next/link";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import type { ScanSummary } from "@/lib/api/types";
import { costTotal, money, percent } from "@/lib/format";

const busy = (s: ScanSummary) =>
  s.status === "queued" || s.status === "parsing" || s.status === "evaluating";

/** The change from `before` to `after` as an up or down figure, or nothing. */
function Change({
  before,
  after,
  format,
}: {
  before: number | null;
  after: number | null;
  format: (n: number) => string;
}) {
  if (before === null || after === null) return <span className="text-ink-3">n/a</span>;
  const d = after - before;
  if (Math.abs(d) < 1e-9) return <span className="text-ink-3">no change</span>;
  return (
    <span className={`fig inline-flex items-center gap-0.5 font-semibold ${d > 0 ? "up" : "down"}`}>
      {d > 0 ? (
        <ArrowUp aria-label="up" size={11} strokeWidth={2.4} />
      ) : (
        <ArrowDown aria-label="down" size={11} strokeWidth={2.4} />
      )}
      {format(Math.abs(d))}
    </span>
  );
}

/**
 * A revision beside the scan it was edited from: resources, monthly cost, coverage and first
 * bottleneck, with the change. Both scans keep their own results, so nothing is computed here.
 */
export function CompareScansDialog({
  base,
  scan,
  parent,
  onClose,
}: {
  base: string;
  scan: ScanSummary;
  parent: ScanSummary;
  onClose: () => void;
}) {
  const known = (s: ScanSummary) =>
    s.monthly !== null && costTotal(s.monthly, s.unpriced).text !== "Unknown" ? s.monthly : null;
  const rows: { label: string; a: string; b: string; change: React.ReactNode }[] = [
    {
      label: "Resources",
      a: parent.resource_count === null ? "n/a" : String(parent.resource_count),
      b: scan.resource_count === null ? "n/a" : String(scan.resource_count),
      change: <Change before={parent.resource_count} after={scan.resource_count} format={String} />,
    },
    {
      label: "Monthly",
      a: costTotal(parent.monthly, parent.unpriced).text,
      b: costTotal(scan.monthly, scan.unpriced).text,
      change: <Change before={known(parent)} after={known(scan)} format={money} />,
    },
    {
      label: "Coverage",
      a: parent.coverage === null ? "n/a" : percent(parent.coverage),
      b: scan.coverage === null ? "n/a" : percent(scan.coverage),
      change: <Change before={parent.coverage} after={scan.coverage} format={percent} />,
    },
    {
      label: "First bottleneck",
      a: parent.first_bottleneck?.label ?? "n/a",
      b: scan.first_bottleneck?.label ?? "n/a",
      change:
        parent.first_bottleneck?.label === scan.first_bottleneck?.label ? (
          <span className="text-ink-3">same</span>
        ) : (
          <span className="font-medium text-ink">moved</span>
        ),
    },
  ];
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={620}
        title={`${scan.label} and ${parent.label}`}
        description={`${scan.label} was made by editing the files of ${parent.label}. Each keeps its own estimate.`}
      >
        {busy(scan) ? (
          <p className="mb-3 text-control text-ink-2" role="status">
            {scan.label} is {scan.status}; its figures appear once it is evaluated.
          </p>
        ) : null}
        <table className="sw-table compact w-full">
          <caption className="sr-only">
            {scan.label} compared with {parent.label}
          </caption>
          <thead>
            <tr>
              <th scope="col">Figure</th>
              <th scope="col" className="num">
                {parent.label}
              </th>
              <th scope="col" className="num">
                {scan.label}
              </th>
              <th scope="col" className="num">
                Change
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}>
                <th scope="row" className="text-left font-normal">
                  {r.label}
                </th>
                <td className="num fig">{r.a}</td>
                <td className="num fig">{r.b}</td>
                <td className="num">{r.change}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-4 flex flex-wrap gap-4 text-control">
          {parent.status === "done" ? (
            <Link href={`${base}/scans/${parent.id}`}>Open {parent.label}</Link>
          ) : null}
          {scan.status === "done" ? (
            <Link href={`${base}/scans/${scan.id}`}>Open {scan.label}</Link>
          ) : null}
        </p>
      </DialogContent>
    </Dialog>
  );
}
