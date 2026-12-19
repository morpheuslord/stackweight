"use client";

import { QueryState } from "@/components/ui/QueryState";
import { useDefinitionSet } from "@/lib/api/hooks/definitions";
import { useProject } from "@/lib/api/hooks/projects";
import { useScenarios } from "@/lib/api/hooks/scans";
import { DefinitionsEditor } from "./DefinitionsEditor";

export function DefinitionsScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const set = useDefinitionSet(project.data?.id);
  const scan = project.data?.latest_scan;
  const scenarios = useScenarios(scan?.id ?? "");
  return (
    <main id="main" className="mx-auto w-full max-w-[1320px] px-6 py-8">
      <QueryState query={set} what="the definition set">
        {set.data && project.data && scan ? (
          <DefinitionsEditor
            key={set.data.id}
            projectId={project.data.id}
            set={set.data}
            scanId={scan.id}
            scanLabel={`Scan ${String(scan.number)}`}
            baseline={scenarios.data?.find((s) => s.is_baseline)}
            canWrite={project.data.my_permissions.includes("definitions.write")}
          />
        ) : null}
      </QueryState>
    </main>
  );
}
