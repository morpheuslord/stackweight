"use client";

import Link from "next/link";
import { AgentSetup } from "@/components/agent/AgentSetup";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { UploadDropzone } from "@/components/upload/UploadDropzone";
import { useProject, useScans, useUploadProgress } from "@/lib/api/hooks/projects";
import { ProjectStats } from "./ProjectStats";
import { ScanHistory } from "./ScanHistory";

export function ProjectHome({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const scans = useScans(project.data?.id);
  const upload = useUploadProgress(project.data?.id);
  const p = project.data;
  const base = `/${org}/p/${slug}`;
  const can = (perm: string) => p?.my_permissions.includes(perm as never) ?? false;

  return (
    <main id="main" className="mx-auto w-full max-w-[1180px] px-6 py-8">
      <QueryState query={project} what="the project">
        {p ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <h1 className="type-heading text-display leading-none">{p.name}</h1>
                <p className="mt-2 text-ink-2">
                  {p.summary}. You are a {p.my_role}.
                </p>
              </div>
              {p.latest_scan ? (
                <Link
                  href={`${base}/scans/${p.latest_scan.id}`}
                  className="inline-flex h-9 items-center rounded-control bg-primary px-3.5 font-medium text-on-primary hover:bg-primary-hover"
                >
                  Open scan {p.latest_scan.number}
                </Link>
              ) : null}
            </div>
            {p.baseline ? <ProjectStats baseline={p.baseline} /> : null}
            <div className="grid gap-6 lg:grid-cols-2">
              {can("scan.create") ? (
                <Panel title="Upload a stack">
                  <UploadDropzone projectId={p.id} current={upload.data ?? null} />
                </Panel>
              ) : (
                <Panel title="Upload a stack">
                  <p className="text-caption text-ink-2">
                    You have view access, so you cannot start scans. Ask a maintainer for editor
                    access.
                  </p>
                </Panel>
              )}
              <Panel title="Scan from your machine">
                <AgentSetup project={p} canManageKeys={can("agentkey.manage")} />
              </Panel>
            </div>
            <section aria-labelledby="scans-heading" className="flex flex-col gap-3">
              <div className="flex items-baseline justify-between gap-4">
                <h2 id="scans-heading" className="type-heading text-h2">
                  Scans
                </h2>
                <p className="text-caption text-ink-3">
                  Each scan keeps its scenarios and the prices it was evaluated with.
                </p>
              </div>
              <QueryState
                query={scans}
                what="scans"
                empty={
                  scans.data?.length === 0 ? "No scans yet. Upload a stack or run the agent." : null
                }
              >
                <ScanHistory base={base} scans={scans.data ?? []} />
              </QueryState>
            </section>
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
