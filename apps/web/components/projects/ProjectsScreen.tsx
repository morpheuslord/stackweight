"use client";

import { QueryState } from "@/components/ui/QueryState";
import { useProjects } from "@/lib/api/hooks/projects";
import { money } from "@/lib/format";
import { ProjectTable } from "./ProjectTable";

export function ProjectsScreen({ org }: { org: string }) {
  const projects = useProjects(org);
  const list = projects.data ?? [];
  const total = list.reduce((s, p) => s + (p.baseline?.monthly ?? 0), 0);
  return (
    <main id="main" className="mx-auto w-full max-w-[1180px] px-6 py-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="type-heading text-display leading-none">Projects</h1>
          <p className="mt-2 text-ink-2">
            Baseline estimates across {org}. Each figure is the latest scan at its saved load.
          </p>
        </div>
        {list.length ? (
          <p className="text-right text-caption text-ink-3">
            Together
            <span className="type-figure block text-h1 text-ink">{money(total)}</span>a month at
            baseline
          </p>
        ) : null}
      </div>
      <QueryState
        query={projects}
        what="projects"
        empty={list.length === 0 ? "This organisation has no projects you can open." : null}
      >
        <ProjectTable org={org} projects={list} />
      </QueryState>
    </main>
  );
}
