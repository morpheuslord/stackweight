"use client";

import Link from "next/link";
import { useRef } from "react";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject } from "@/lib/api/hooks/projects";
import { useSettle } from "@/lib/motion";

/** What the latest scan could not price or had to assume. */
export function CoverageScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        eyebrow={p?.latest_scan ? `scan ${String(p.latest_scan.number)} · baseline` : slug}
        title="Coverage"
        lede="What Stackweight could not price or had to assume."
      />
      <QueryState query={project} what="the project">
        {p?.latest_scan ? (
          <Link className="link" href={`/${org}/p/${slug}/scans/${p.latest_scan.id}`}>
            Open scan {p.latest_scan.number}
          </Link>
        ) : (
          <p className="text-ink-3">No scans yet.</p>
        )}
      </QueryState>
      <SheetFoot sheet="10" title="Coverage" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}
