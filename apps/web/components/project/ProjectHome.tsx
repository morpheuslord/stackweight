"use client";

import { ArrowRight, BookOpen, KeyRound, Upload } from "lucide-react";
import Link from "next/link";
import { useRef } from "react";
import { AgentSetup } from "@/components/agent/AgentSetup";
import { Badge } from "@/components/ui/Badge";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { UploadDropzone } from "@/components/upload/UploadDropzone";
import { usePricingStatus } from "@/lib/api/hooks/admin";
import { useProject, useScans, useUploadProgress } from "@/lib/api/hooks/projects";
import { ago } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { now } from "@/lib/now";
import { downloadingNote } from "@/lib/prices";
import { ProjectStats } from "./ProjectStats";
import { ScanHistory } from "./ScanHistory";

export function ProjectHome({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const scans = useScans(project.data?.id);
  const upload = useUploadProgress(project.data?.id);
  const p = project.data;
  // Only asked when the baseline has unpriced items, to say whether prices are on the way.
  const prices = usePricingStatus((p?.baseline?.unpriced ?? 0) > 0);
  const base = `/${org}/p/${slug}`;
  const can = (perm: string) => p?.my_permissions.includes(perm as never) ?? false;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p)]);

  return (
    <main id="main" ref={ref} className="page max-w-[1400px]">
      <QueryState query={project} what="the project">
        {p ? (
          <>
            <PageHead
              eyebrow={p.summary.toLowerCase().replace(/, /g, " · ")}
              title={p.name}
              lede={
                p.latest_scan
                  ? `Baseline scenario at scan ${String(p.latest_scan.number)}. You are a ${p.my_role}.`
                  : `No scans yet. Upload a stack or run the agent. You are a ${p.my_role}.`
              }
              actions={
                <>
                  {can("scan.create") ? (
                    <a href="#upload" className="btn no-underline">
                      <Upload aria-hidden size={14} />
                      Upload a stack
                    </a>
                  ) : null}
                  {p.latest_scan ? (
                    <Link
                      href={`${base}/scans/${p.latest_scan.id}`}
                      className="btn primary no-underline"
                    >
                      Open scan {p.latest_scan.number}
                      <ArrowRight aria-hidden size={14} />
                    </Link>
                  ) : null}
                </>
              }
            />
            {p.baseline ? (
              <ProjectStats
                baseline={p.baseline}
                coverageHref={`${base}/coverage`}
                pricesNote={downloadingNote(prices.data)}
              />
            ) : null}
            <div className="mt-5 grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
              <QueryState
                query={scans}
                what="scans"
                empty={
                  scans.data?.length === 0 ? "No scans yet. Upload a stack or run the agent." : null
                }
              >
                <ScanHistory
                  base={base}
                  scans={scans.data ?? []}
                  baselineId={p.latest_scan?.id}
                  project={p}
                />
              </QueryState>
              <div className="flex flex-col gap-5">
                <section
                  id="upload"
                  aria-labelledby="upload-heading"
                  className="sheet scroll-mt-28"
                  data-settle
                >
                  <h2
                    id="upload-heading"
                    className="border-b border-line px-[18px] py-3.5 text-h3 font-semibold"
                  >
                    Upload a stack
                  </h2>
                  <div className="p-[18px]">
                    {can("scan.create") ? (
                      <UploadDropzone projectId={p.id} current={upload.data ?? null} />
                    ) : (
                      <p className="text-caption text-ink-2">
                        You have view access, so you cannot start scans. Ask a maintainer for editor
                        access.
                      </p>
                    )}
                  </div>
                </section>
                <section aria-labelledby="agent-heading" className="sheet" data-settle>
                  <header className="flex items-center gap-3 border-b border-line px-[18px] py-3.5">
                    <h2 id="agent-heading" className="text-h3 font-semibold">
                      Agent
                    </h2>
                    <span className="flex-1" />
                    {p.last_agent_contact ? (
                      <Badge tone="low" dot>
                        connected
                      </Badge>
                    ) : (
                      <Badge dashed>not set up</Badge>
                    )}
                  </header>
                  <div className="flex flex-col gap-3 p-[18px]">
                    {p.last_agent_contact ? (
                      <p className="text-caption text-ink-2">
                        Last contact from{" "}
                        <span className="font-semibold text-ink">
                          {p.last_agent_contact.key_name}
                        </span>
                        , {ago(p.last_agent_contact.at, now())}, sent scan{" "}
                        {p.last_agent_contact.scan_number}.
                      </p>
                    ) : null}
                    <AgentSetup project={p} canManageKeys={can("agentkey.manage")} />
                    <div className="flex flex-wrap items-center gap-3">
                      {can("project.access.manage") ? (
                        <Link href={`${base}/access`} className="btn sm no-underline">
                          <KeyRound aria-hidden size={13} />
                          Manage keys
                        </Link>
                      ) : null}
                      <a
                        href="https://morpheuslord.github.io/stackweight/getting-started/agent/"
                        className="link inline-flex items-center gap-1.5 text-caption"
                        rel="noreferrer"
                        target="_blank"
                      >
                        <BookOpen aria-hidden size={13} />
                        Agent docs
                      </a>
                    </div>
                  </div>
                </section>
              </div>
            </div>
          </>
        ) : null}
      </QueryState>
      <SheetFoot sheet="03" title={p?.name ?? "Project"} extra={[{ k: "ref", v: org }]} />
    </main>
  );
}
