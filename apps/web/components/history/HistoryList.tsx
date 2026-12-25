"use client";

import { CircleAlert } from "lucide-react";
import Link from "next/link";
import { memo, useMemo } from "react";
import { CalcProgressView } from "@/components/ui/CalcProgress";
import type { Branch, EventRow, HistoryRow, Project, ScanRow, ScanSummary } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { costTotal } from "@/lib/format";
import { dollars, plural, scanTitle, users, when } from "@/lib/history/format";
import { railOf, type RailRow } from "@/lib/history/rail";
import { deploymentNotes } from "@/lib/history/tags";
import { Delta, Tag } from "./parts";
import { RowRail, railWidth } from "./RowRail";
import { ScanRowMenu } from "./ScanRowMenu";

const isBusy = (s: ScanSummary) => s.status !== "done" && s.status !== "failed";

const HOW: Record<ScanSummary["source"], string> = {
  agent: "from the agent",
  upload: "upload",
  merge: "merge",
  restore: "brought back",
};

/** Who sent a scan: "CJ, from the agent" or "Dev K, upload". */
function sender(s: ScanSummary): string {
  const how = HOW[s.source];
  const name = s.author.name;
  return name && !/^(agent|upload)$/i.test(name)
    ? `${name}, ${how}`
    : how.replace(/^./, (c) => c.toUpperCase());
}

function eventBy(e: EventRow): string {
  if (e.by === "schedule") return "on schedule";
  if (e.by === "update") return "after the update";
  return e.by && e.by !== "somebody" ? `by ${e.by}` : "";
}

const EventLine = memo(function EventLine({ row, rail }: { row: EventRow; rail: RailRow }) {
  return (
    <li className="hx-row event">
      <RowRail row={rail} />
      <div className="cell">
        <span className="font-medium">{row.title}</span>{" "}
        <span className="text-ink-3">{row.detail}</span>
        <div className="sub">
          <span>{[when(row.at), eventBy(row)].filter(Boolean).join(", ")}</span>
        </div>
      </div>
      <span className="cell counts text-ink-3">no code changed</span>
      <div className="cell money">
        <Delta value={row.delta_usd} />
      </div>
      <span />
    </li>
  );
});

interface ScanLineProps {
  row: ScanRow;
  rail: RailRow;
  parent: ScanSummary | undefined;
  isHead: boolean;
  base: string;
  project: Project;
  scans: ScanSummary[];
  liveScan: ScanSummary | undefined;
  picked: boolean;
  onPick: ((number: number) => void) | undefined;
}

const ScanLine = memo(function ScanLine({
  row,
  rail,
  parent,
  isHead,
  base,
  project,
  scans,
  liveScan,
  picked,
  onPick,
}: ScanLineProps) {
  const s = row.scan;
  const title = scanTitle(s);
  const done = s.status === "done";
  // A total without some of its parts is never shown as if it were whole.
  const total = costTotal(row.total_usd, row.total_usd === null ? 1 : s.unpriced);
  const c = s.counts;
  const first = s.parents[0];
  const href = !done
    ? null
    : first
      ? `${base}/compare?from=${encodeURIComponent(parent ? String(parent.number) : first)}&to=${String(s.number)}`
      : `${base}/scans/${s.id}`;
  // Against the load of its time: a scan of last month did not fail what is asked today.
  const short = s.holds_users !== null && s.needs_users !== null && s.holds_users < s.needs_users;
  return (
    <li className={cn("hx-row", picked && "picked")} id={`scan-${String(s.number)}`}>
      <RowRail row={rail} live={s.live} />
      <div className="cell">
        <div className="hd">
          {href ? (
            <Link className="ttl" href={href}>
              {title}
            </Link>
          ) : (
            <span className="ttl">{title}</span>
          )}
          {s.live ? <Tag tone="live">live</Tag> : null}
          {s.tags
            .filter((t) => t !== "live")
            .map((t) => (
              <Tag key={t}>{t}</Tag>
            ))}
          {isHead ? (
            <Link className="hx-tag name" href={`${base}/branches`} title={`Latest on ${s.branch}`}>
              {s.branch}
            </Link>
          ) : null}
          {deploymentNotes(s, parent).map((n) => (
            <Tag key={n}>{n}</Tag>
          ))}
        </div>
        {isBusy(s) ? (
          <div className="mt-1.5 max-w-[360px]">
            <CalcProgressView
              variant="block"
              label={`${title} progress`}
              idle={
                s.status === "queued"
                  ? "Waiting for its turn"
                  : s.status === "parsing"
                    ? "Reading the files"
                    : "Working out price and load"
              }
              progress={null}
            />
          </div>
        ) : s.status === "failed" ? (
          <p className="why flex items-start gap-1.5">
            <CircleAlert aria-hidden size={14} className="mt-0.5 flex-none text-error" />
            <span>
              <span className="font-semibold text-error">Not read.</span>{" "}
              {s.error ?? "The scan could not be read. Check the files and send it again."}
            </span>
          </p>
        ) : row.headline ? (
          <div className="why">{row.headline}</div>
        ) : row.comparison === "working" ? (
          <div className="why">Working out what changed</div>
        ) : row.comparison === "failed" ? (
          <div className="why">
            What changed could not be worked out by itself. Open the comparison to try again.
          </div>
        ) : null}
        <div className="sub">
          <span>#{s.number}</span>
          {s.short_id ? <span className="hx-hash max-sm:hidden">{s.short_id}</span> : null}
          <span>{sender(s)}</span>
          <span>{when(s.created_at)}</span>
          {done && s.holds_users !== null ? (
            <span className={short ? "text-up" : undefined}>
              holds {users(s.holds_users)} users
            </span>
          ) : null}
          {done && s.unpriced ? <span>{plural(s.unpriced, "item")} not priced</span> : null}
        </div>
      </div>
      <span className="cell counts">
        {!done || !c ? null : !first ? (
          <span className="text-ink-3">{plural(c.resources, "resource")}</span>
        ) : (
          <>
            {c.added ? <span aria-label={`${String(c.added)} added`}>+{c.added}</span> : null}
            {c.changed ? (
              <span aria-label={`${String(c.changed)} changed`}>~{c.changed}</span>
            ) : null}
            {c.removed ? (
              <span aria-label={`${String(c.removed)} removed`}>−{c.removed}</span>
            ) : null}
          </>
        )}
      </span>
      <div className="cell money">
        {done ? (
          <>
            <b className="hx-num" title={total.note ?? undefined}>
              {total.text === "Unknown" ? "Unknown" : dollars(row.total_usd)}
            </b>
            {first && row.total_usd !== null ? <Delta value={row.delta_usd} /> : null}
          </>
        ) : null}
      </div>
      <span className="cell ends">
        <ScanRowMenu base={base} project={project} scan={s} scans={scans} live={liveScan} />
        {onPick && done ? (
          <input
            type="checkbox"
            className="hx-pick"
            checked={picked}
            aria-label={`Pick scan ${String(s.number)} to compare`}
            onChange={() => {
              onPick(s.number);
            }}
          />
        ) : null}
      </span>
    </li>
  );
});

/**
 * Scans and what happened between them, newest first, with the lines of their branches. The
 * rows come a page at a time, and rows out of view are not laid out, so 500 scans stay quick.
 */
export function HistoryList({
  base,
  project,
  rows,
  branches,
  scans,
  picked = [],
  onPick,
}: {
  base: string;
  project: Project;
  rows: HistoryRow[];
  branches: Branch[];
  /** Every scan of the project, for parents that aren't on the page. */
  scans: ScanSummary[];
  picked?: number[];
  onPick?: (number: number) => void;
}) {
  const main = branches.find((b) => b.protected)?.name ?? "main";
  const rail = useMemo(() => railOf(rows, main), [rows, main]);
  const byId = useMemo(() => {
    const m = new Map(scans.map((s) => [s.id, s]));
    for (const r of rows) if (r.kind === "scan") m.set(r.scan.id, r.scan);
    return m;
  }, [scans, rows]);
  const heads = useMemo(() => {
    const listed = new Set(
      branches.map((b) => (b.head?.branch === b.name ? b.head.id : null)).filter(Boolean),
    );
    return listed;
  }, [branches]);
  const live = useMemo(() => [...byId.values()].find((s) => s.live), [byId]);
  return (
    <ol
      className="hx-list"
      aria-label="Scans, newest first"
      ref={(el) => {
        el?.style.setProperty("--rail", `${String(railWidth(rail.lanes))}px`);
      }}
    >
      {rows.map((r, i) => {
        const line = rail.rows[i];
        if (!line) return null;
        if (r.kind !== "scan") return <EventLine key={r.id} row={r} rail={line} />;
        return (
          <ScanLine
            key={r.scan.id}
            row={r}
            rail={line}
            parent={byId.get(r.scan.parents[0] ?? "")}
            isHead={heads.has(r.scan.id)}
            base={base}
            project={project}
            scans={scans}
            liveScan={live}
            picked={picked.includes(r.scan.number)}
            onPick={onPick}
          />
        );
      })}
    </ol>
  );
}
