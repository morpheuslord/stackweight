"use client";

import { useRef } from "react";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject, useScans } from "@/lib/api/hooks/projects";
import { useSettle } from "@/lib/motion";
import { ScanHistory } from "./ScanHistory";

/** Every scan of a project, newest first. */
export function ScansScreen({
  org,
  slug,
  compare = null,
}: {
  org: string;
  slug: string;
  /** A revision to compare with the scan it was edited from, from `?compare=`. */
  compare?: string | null;
}) {
  const project = useProject(org, slug);
  const scans = useScans(project.data?.id);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(scans.data)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        eyebrow={`project · ${slug}`}
        title="Scans"
        lede="Each scan keeps its scenarios and the prices it was evaluated with."
      />
      <QueryState
        query={scans}
        what="scans"
        empty={scans.data?.length === 0 ? "No scans yet. Upload a stack or run the agent." : null}
      >
        <div data-settle>
          <ScanHistory
            base={`/${org}/p/${slug}`}
            scans={scans.data ?? []}
            project={project.data}
            compareId={compare}
          />
        </div>
      </QueryState>
      <SheetFoot sheet="03b" title="Scans" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}
