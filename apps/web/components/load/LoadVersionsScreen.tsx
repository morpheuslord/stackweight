"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { Delta } from "@/components/history/parts";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Field";
import { PageHead } from "@/components/ui/PageHead";
import { EmptyMark, QueryState, Skeleton } from "@/components/ui/QueryState";
import {
  useBranches,
  useChange,
  useLoadChange,
  useLoadVersions,
  useRestoreLoad,
} from "@/lib/api/hooks/history";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import type { Change, DiffLine, LoadVersion, ScanSummary, StepKind } from "@/lib/api/types";
import { dollars, plural, scanOption, users, when } from "@/lib/history/format";
import { useSettle } from "@/lib/motion";
import { toast } from "@/lib/toast";
import { ChangeLoadDialog } from "./ChangeLoadDialog";

/** What users are said to do, with its own history beside the code's. */
export function LoadVersionsScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const project = useProject(org, slug);
  const p = project.data;
  const versions = useLoadVersions(p?.id);
  const [editing, setEditing] = useState(false);
  const list = versions.data ?? [];
  const canWrite = p?.my_permissions.includes("definitions.write") ?? false;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [versions.isSuccess]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Load versions"
        lede="What you say your users do, with its own history. Every scan remembers which version it was worked out with."
        actions={
          list.length ? (
            <>
              <Link className="btn no-underline" href={`${base}/load`}>
                See the flow
              </Link>
              {canWrite ? (
                <Button
                  variant="primary"
                  onClick={() => {
                    setEditing(true);
                  }}
                >
                  Change the load
                </Button>
              ) : null}
            </>
          ) : undefined
        }
      />
      <QueryState query={project.isError ? project : versions} what="the load versions" rows={5}>
        {list.length ? (
          <>
            <CodeOrLoad base={base} projectId={p?.id ?? ""} versions={list} />
            <section className="sheet mt-[18px]" aria-label="All versions" data-settle>
              <ol>
                {list.map((v) => (
                  <Version key={v.id} projectId={p?.id ?? ""} version={v} canWrite={canWrite} />
                ))}
              </ol>
            </section>
            {list.length > 1 ? <TwoVersions projectId={p?.id ?? ""} versions={list} /> : null}
          </>
        ) : (
          <section
            className="sheet flex flex-col items-start gap-4 px-8 py-10 sm:flex-row sm:items-center"
            data-settle
          >
            <EmptyMark />
            <div>
              <h2 className="text-h3 font-semibold">No load definition yet</h2>
              <p className="mt-1 max-w-[62ch] text-control text-ink-2">
                Say how many users you have and what they do. Every save becomes a version here,
                with what it did to the price and to the users your system can hold.
              </p>
              <Link className="btn primary mt-4 no-underline" href={`${base}/definitions`}>
                Describe your load
              </Link>
            </div>
          </section>
        )}
      </QueryState>
      {editing && p ? (
        <ChangeLoadDialog
          base={base}
          projectId={p.id}
          next={(list[0]?.version ?? 0) + 1}
          onClose={() => {
            setEditing(false);
          }}
        />
      ) : null}
    </main>
  );
}

const PARTS: { title: string; note: string; kinds: StepKind[] }[] = [
  {
    title: "The code did",
    note: "Edits, and what moved because of them",
    kinds: ["add", "remove", "change", "follow"],
  },
  { title: "The load did", note: "What you say your users do", kinds: ["load"] },
  { title: "Provider prices did", note: "Same resources, new price list", kinds: ["price"] },
  { title: "Priced for the first time", note: "Not new spending", kinds: ["priced"] },
];

/**
 * The two scans worth looking at first: the live one and the newest. When they are the same,
 * the last scan before the load changed.
 */
export function firstPair(
  versions: LoadVersion[],
  scans: ScanSummary[],
): [number | null, number | null] {
  const ready = scans.filter((s) => s.status === "done").map((s) => s.number);
  const newest = Math.max(0, ...ready);
  const live = scans.find((s) => s.live)?.number;
  if (live !== undefined && live < newest) return [live, newest];
  const used = versions.find((v) => v.used_by.some((n) => ready.includes(n)));
  const before = versions
    .filter((v) => used && v.version < used.version)
    .flatMap((v) => v.used_by)
    .filter((n) => ready.includes(n) && n < newest);
  return [before.length ? Math.max(...before) : null, newest || null];
}

function CodeOrLoad({
  base,
  projectId,
  versions,
}: {
  base: string;
  projectId: string;
  versions: LoadVersion[];
}) {
  const scans = useScans(projectId);
  const branches = useBranches(projectId);
  const line = branches.data?.find((b) => b.protected)?.name ?? "main";
  // One line only: a branch's scans would compare unlike with unlike.
  const ready = (scans.data ?? []).filter((s) => s.status === "done" && s.branch === line);
  const [a, setA] = useState<string | null>(null);
  const [b, setB] = useState<string | null>(null);
  const [guessA, guessB] = firstPair(versions, ready);
  const from = a ?? (guessA ? String(guessA) : "");
  const to = b ?? (guessB ? String(guessB) : "");
  const change = useChange(projectId, from, to, false);
  if (ready.length < 2 || !from || !to) return null;
  const done = change.data?.state === "done" ? change.data.change : null;
  return (
    <section className="sheet" aria-labelledby="whose-heading" data-settle>
      <div className="hx-tools">
        <h2 id="whose-heading" className="flex-1 basis-52 font-semibold">
          Was it the code or the load?
        </h2>
        <ScanPick label="From scan" value={from} scans={ready} onChange={setA} />
        <span className="text-caption text-ink-3">to</span>
        <ScanPick label="To scan" value={to} scans={ready} onChange={setB} />
      </div>
      {change.isError ? (
        <QueryState query={change} what="the comparison">
          {null}
        </QueryState>
      ) : done ? (
        <Shares change={done} base={base} from={from} to={to} />
      ) : (
        <Skeleton label="Working out the difference" rows={2} />
      )}
    </section>
  );
}

function ScanPick({
  label,
  value,
  scans,
  onChange,
}: {
  label: string;
  value: string;
  scans: ScanSummary[];
  onChange: (n: string) => void;
}) {
  return (
    <Select
      compact
      aria-label={label}
      className="!w-auto max-w-[230px]"
      value={value}
      onChange={(e) => {
        onChange(e.target.value);
      }}
    >
      {scans.map((s) => (
        <option key={s.id} value={String(s.number)}>
          {scanOption(s)}
        </option>
      ))}
    </Select>
  );
}

function Shares({
  change,
  base,
  from,
  to,
}: {
  change: Change;
  base: string;
  from: string;
  to: string;
}) {
  const rows = PARTS.map((p) => {
    const steps = change.steps.filter((s) => p.kinds.includes(s.kind));
    return { ...p, n: steps.length, usd: steps.reduce((a, s) => a + (s.usd ?? 0), 0) };
  }).filter((r, i) => i < 2 || r.n > 0);
  return (
    <>
      <dl className="hx-shares">
        {rows.map((r) => (
          <div key={r.title}>
            <dt>
              {r.title}
              <small>{r.note}</small>
            </dt>
            <dd>
              <Delta value={r.usd} className={r.kinds[0] === "priced" ? "open" : ""} />
            </dd>
          </div>
        ))}
      </dl>
      <p className="hx-foot">
        Together {dollars(change.before.total_usd)} became {dollars(change.after.total_usd)}.{" "}
        <Link className="link" href={`${base}/compare?from=${from}&to=${to}`}>
          See every step
        </Link>
      </p>
    </>
  );
}

/** The lines a version changed, without colour. */
export function DiffLines({ lines }: { lines: DiffLine[] }) {
  if (!lines.length) return null;
  return (
    <div className="hx-diff">
      {lines.map((l, i) => (
        <div key={i} className={l.op === "+" ? "plus" : l.op === "-" ? "minus" : ""}>
          <span aria-label={l.op === "+" ? "Added" : l.op === "-" ? "Removed" : ""} role="img">
            {l.op === "-" ? "−" : l.op}
          </span>
          <code>{l.text}</code>
        </div>
      ))}
    </div>
  );
}

/** "holds 160 fewer users", or nothing when it is the same or not known. */
export function holdsWords(before: number | null, after: number | null): string | null {
  if (before === null || after === null) return null;
  const d = after - before;
  if (Math.abs(d) < Math.max(1, before * 0.005)) return null;
  return `holds ${users(Math.abs(d))} ${d < 0 ? "fewer" : "more"} users`;
}

/** Scan numbers as ranges: "#13 to #18, #20". */
export function ranges(numbers: number[]): string {
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  const out: [number, number][] = [];
  for (const n of sorted) {
    const last = out.at(-1);
    if (last && n === last[1] + 1) last[1] = n;
    else out.push([n, n]);
  }
  return out
    .map(([a, b]) => (a === b ? `#${String(a)}` : `#${String(a)} to #${String(b)}`))
    .join(", ");
}

const SHOWN = 8;

function Version({
  projectId,
  version: v,
  canWrite,
}: {
  projectId: string;
  version: LoadVersion;
  canWrite: boolean;
}) {
  const again = useRestoreLoad(projectId);
  const [all, setAll] = useState(false);
  const lines = all ? v.lines : v.lines.slice(0, SHOWN);
  const held = holdsWords(v.holds_before, v.holds_after);
  return (
    <li className="hx-version">
      <span className="hx-num text-ink-3">v{v.version}</span>
      <div className="min-w-0">
        <b className="font-semibold">{v.message ?? "No message"}</b>
        <DiffLines lines={lines} />
        {lines.length < v.lines.length ? (
          <button
            type="button"
            className="link text-caption"
            onClick={() => {
              setAll(true);
            }}
          >
            Show {plural(v.lines.length - lines.length, "more line")}
          </button>
        ) : null}
        <span className="block text-caption text-ink-3">
          {[v.author.name, when(v.at)].filter(Boolean).join(", ")}.{" "}
          {v.used_by.length
            ? `Used by scan ${ranges(v.used_by)}`
            : "No scan was worked out with it yet"}
        </span>
      </div>
      <div className="effect">
        {v.delta_usd === null ? null : (
          <>
            <Delta value={v.delta_usd} className="block text-[16px]" />
            <span className="text-caption text-ink-3">a month</span>
          </>
        )}
        {held ? <span className="block text-caption text-ink-3">{held}</span> : null}
      </div>
      {v.current ? (
        <span className="use text-caption text-ink-3">In use</span>
      ) : canWrite ? (
        <Button
          size="sm"
          className="use"
          pending={again.isPending}
          aria-label={`Use again: version ${String(v.version)}`}
          onClick={() => {
            again.mutate(v, {
              onSuccess: () => {
                toast({
                  title: `v${String(v.version)} is in use again`,
                  tone: "ok",
                });
              },
              onError: (e) => {
                toast({ title: e.message, tone: "err" });
              },
            });
          }}
        >
          Use again
        </Button>
      ) : (
        <span />
      )}
    </li>
  );
}

function TwoVersions({ projectId, versions }: { projectId: string; versions: LoadVersion[] }) {
  const [a, setA] = useState(versions[versions.length - 1]?.version ?? 0);
  const [b, setB] = useState(versions[0]?.version ?? 0);
  const diff = useLoadChange(projectId, a, b);
  const d = diff.data;
  const held = d ? holdsWords(d.holds_before, d.holds_after) : null;
  const pick = (label: string, value: number, set: (n: number) => void) => (
    <Select
      compact
      aria-label={label}
      className="!w-auto max-w-[260px]"
      value={String(value)}
      onChange={(e) => {
        set(Number(e.target.value));
      }}
    >
      {versions.map((v) => (
        <option key={v.id} value={String(v.version)}>
          v{v.version}
          {v.message ? `: ${v.message}` : ""}
        </option>
      ))}
    </Select>
  );
  return (
    <section className="sheet mt-[18px]" aria-labelledby="two-heading" data-settle>
      <div className="hx-tools">
        <h2 id="two-heading" className="flex-1 basis-52 font-semibold">
          Compare two versions
        </h2>
        {pick("From version", a, setA)}
        <span className="text-caption text-ink-3">to</span>
        {pick("To version", b, setB)}
      </div>
      <div className="px-6 py-4">
        {a === b ? (
          <p className="text-control text-ink-2">Choose two different versions.</p>
        ) : (
          <QueryState query={diff} what="the two versions" rows={2}>
            {d ? (
              <>
                <p className="text-control">
                  {d.delta_usd === null ? (
                    "No scan has been priced with both yet."
                  ) : (
                    <>
                      On scan #{d.scan ?? ""} this is <Delta value={d.delta_usd} /> a month
                      {held ? ` and it ${held}` : ""}.
                    </>
                  )}
                </p>
                <DiffLines lines={d.lines} />
                {d.lines.length ? null : (
                  <p className="text-control text-ink-2">The two are the same.</p>
                )}
              </>
            ) : null}
          </QueryState>
        )}
      </div>
    </section>
  );
}
