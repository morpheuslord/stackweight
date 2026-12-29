"use client";

import { useRef } from "react";
import { OwnPrices } from "@/components/prices/OwnPrices";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useProject } from "@/lib/api/hooks/projects";
import { useSettle } from "@/lib/motion";
import { DeleteProject } from "./DeleteProject";
import { ProjectSettingsForm } from "./ProjectSettingsForm";

/** Project settings: name, default regions, currency, uploads, discounts, commitments, own prices, delete. */
export function ProjectSettingsScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        eyebrow={`project · ${slug}`}
        title="Settings"
        lede={`Project settings change how ${p?.name ?? slug} is priced. Organisation settings apply to every project in ${org}.`}
      />
      <QueryState query={project} what="the project">
        {p ? (
          <div data-settle>
            <ProjectSettingsForm
              key={`${p.name}\n${JSON.stringify(p.settings)}`}
              org={org}
              project={p}
            />
            <OwnPrices project={p} />
            <DeleteProject org={org} project={p} />
          </div>
        ) : null}
      </QueryState>
      <SheetFoot sheet="12" title="Settings" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}
