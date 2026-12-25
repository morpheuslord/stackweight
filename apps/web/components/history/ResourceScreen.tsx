"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef } from "react";
import { valueText } from "@/components/compare/ResourcesTab";
import { Select } from "@/components/ui/Field";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { ApiError } from "@/lib/api/errors";
import { useBranches, useResourceLife } from "@/lib/api/hooks/history";
import { useProject } from "@/lib/api/hooks/projects";
import type { ChangeStatus, ResourceVersion } from "@/lib/api/types";
import { day, dollars } from "@/lib/history/format";
import { deltaOf, lastSet, scanBefore } from "@/lib/history/life";
import { useUrlState } from "@/lib/history/useUrlState";
import { useSettle } from "@/lib/motion";
import { LifeChart } from "./LifeChart";
import { Delta, Mark, type MarkKind } from "./parts";

const KIND: Record<ChangeStatus, MarkKind> = {
  added: "add",
  removed: "remove",
  changed: "change",
  follows: "follow",
  same: "same",
};

const EVENT: Record<Exclude<ResourceVersion["kind"], "scan">, MarkKind> = {
  load: "load",
  prices: "price",
  update: "priced",
  settings: "change",
};

/** The last part of an address: "db.primary" reads as primary. */
function nameOf(address: string): string {
  return address.replace(/^.*:/, "").split(".").slice(-1)[0] ?? address;
}

/** One resource through every scan of a branch: its price, its settings and who set them. */
export function ResourceScreen({ org, slug }: { org: string; slug: string }) {
  const base = `/${org}/p/${slug}`;
  const [q, setQ] = useUrlState();
  const router = useRouter();
  const address = q.get("address") ?? "";
  const project = useProject(org, slug);
  const branches = useBranches(project.data?.id);
  // The server knows the first branch as "main", whatever it is called now.
  const main = branches.data?.find((b) => b.protected)?.name ?? "main";
  const branch = q.get("branch") ?? main;
  const life = useResourceLife(project.data?.id, address, branch);
  const missing = life.error instanceof ApiError && life.error.status === 404;
  const versions = life.data?.versions ?? [];
  const last = versions.at(-1);
  const newest = scanBefore(versions, versions.length);
  const gone = last?.status === "removed";
  const priced = gone ? versions.at(-2) : last;
  const values = lastSet(versions);
  // The scans in which nothing happened to it say nothing new.
  const moved = versions
    .map((v, i) => ({ v, d: deltaOf(versions, i) }))
    .filter((x) => x.v.status !== "same")
    .reverse();
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [life.isSuccess]);
  const label =
    versions.find((v) => v.status === "added")?.title.replace(/ added$/, "") ?? nameOf(address);
  return (
    <main id="main" ref={ref} className="page">
      <button
        type="button"
        className="link mb-2.5 inline-flex items-center gap-1.5 text-caption"
        onClick={() => {
          if (window.history.length > 1) router.back();
          else router.push(`${base}/compare`);
        }}
      >
        <ArrowLeft aria-hidden size={13} /> Back
      </button>
      <PageHead
        title={label || "Resource"}
        lede={<span className="font-mono text-[13px] break-all">{address}</span>}
        actions={
          (branches.data?.length ?? 0) > 1 ? (
            <label className="flex items-center gap-2 text-control text-ink-2">
              On
              <Select
                compact
                className="!w-auto"
                value={branch}
                onChange={(e) => {
                  setQ({ branch: e.target.value === main ? null : e.target.value });
                }}
              >
                {branches.data?.map((b) => (
                  <option key={b.id}>{b.name}</option>
                ))}
              </Select>
            </label>
          ) : undefined
        }
      />
      {address ? (
        <QueryState
          query={
            project.isError ? project : missing ? { ...life, isError: false, error: null } : life
          }
          what="this resource"
          empty={
            missing || (life.isSuccess && !versions.length)
              ? `No scan on ${branch} has it. Choose another branch, or open it from a comparison.`
              : null
          }
        >
          <section className="sheet hx-chart" aria-labelledby="life-heading" data-settle>
            <div className="hx-chart-top">
              <div>
                <h2 id="life-heading" className="text-caption font-normal text-ink-3">
                  {gone
                    ? `Removed in scan #${String(last.number)}. It was`
                    : `In scan #${String(newest?.number ?? "")}${last?.kind === "scan" ? "" : ", now"}`}
                </h2>
                <p className="hx-num text-[34px] leading-tight">
                  {dollars(priced?.usd)}
                  {priced?.usd === null ? null : (
                    <span className="text-body font-medium text-ink-3"> a month</span>
                  )}
                </p>
              </div>
              <span className="text-caption text-ink-3">Price in each scan on {branch}</span>
            </div>
            <LifeChart
              versions={versions}
              hrefOf={(v, i) => {
                const before = scanBefore(versions, i);
                return before && v.kind === "scan"
                  ? `${base}/compare?from=${String(before.number)}&to=${String(v.number)}`
                  : null;
              }}
            />
          </section>
          <section className="sheet mt-[18px]" aria-labelledby="values-heading" data-settle>
            <div className="hx-tools">
              <h2 id="values-heading" className="font-semibold">
                Who set each value
              </h2>
            </div>
            {values.length ? (
              <div role="table" aria-labelledby="values-heading">
                <div className="hx-value-row head" role="row">
                  <span role="columnheader">Setting</span>
                  <span role="columnheader">Value now</span>
                  <span role="columnheader">Last changed by</span>
                  <span role="columnheader" className="text-right">
                    Effect
                  </span>
                </div>
                {values.map((x) => {
                  const i = versions.indexOf(x.by);
                  // The price of one edit among several is in the comparison, not here.
                  const alone = x.by.attributes.length === 1;
                  return (
                    <div key={x.name} className="hx-value-row" role="row">
                      <code role="cell">{x.name}</code>
                      <b role="cell" className="font-medium break-words">
                        {valueText(x.value)}
                      </b>
                      <span role="cell" className="text-ink-3">
                        {x.by.author.name ? `${x.by.author.name} in ` : ""}
                        <ScanLink base={base} versions={versions} at={i} />
                      </span>
                      <span role="cell" className="text-right">
                        {alone ? <Delta value={deltaOf(versions, i)} /> : null}
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="px-5 py-5 text-control text-ink-2">
                No setting changed since{" "}
                {versions[0] ? `scan #${String(versions[0].number)}` : "the first scan"}.
              </p>
            )}
          </section>
          <section className="sheet mt-[18px]" aria-labelledby="changes-heading" data-settle>
            <div className="hx-tools">
              <h2 id="changes-heading" className="font-semibold">
                Every change to its price
              </h2>
            </div>
            <ol className="hx-life">
              {moved.map(({ v, d }) => (
                <li key={v.id}>
                  <span className="day text-caption text-ink-3">{day(v.at)}</span>
                  <Mark kind={v.kind === "scan" ? KIND[v.status] : EVENT[v.kind]} />
                  <span className="min-w-0">
                    <span className="font-medium">{v.title}</span>
                    <span className="block text-caption text-ink-3">
                      {v.kind === "scan" ? (
                        <>
                          <ScanLink base={base} versions={versions} at={versions.indexOf(v)} /> on{" "}
                          {v.branch}
                        </>
                      ) : (
                        "no code changed"
                      )}
                      {v.author.name ? `, ${v.author.name}` : ""}
                      {v.attributes[0]?.file ? (
                        <>
                          , <code>{place(v)}</code>
                        </>
                      ) : null}
                    </span>
                  </span>
                  {v === versions[0] ? (
                    <span className="hx-num">{dollars(v.usd)}</span>
                  ) : (
                    <Delta value={d} />
                  )}
                </li>
              ))}
            </ol>
          </section>
        </QueryState>
      ) : (
        <p className="text-ink-2">
          Open a resource from a comparison to see its price and settings through the scans.
        </p>
      )}
    </main>
  );
}

function place(v: ResourceVersion): string {
  const a = v.attributes[0];
  return a?.file ? `${a.file}${a.line ? `:${String(a.line)}` : ""}` : "";
}

/** Leads to what that scan changed; the first one opens by itself. */
function ScanLink({
  base,
  versions,
  at,
}: {
  base: string;
  versions: ResourceVersion[];
  at: number;
}) {
  const v = versions[at];
  if (!v) return null;
  const before = scanBefore(versions, at);
  return (
    <Link
      className="link"
      href={
        before
          ? `${base}/compare?from=${String(before.number)}&to=${String(v.number)}`
          : `${base}/scans/${v.scan}`
      }
    >
      scan #{v.number}
    </Link>
  );
}
