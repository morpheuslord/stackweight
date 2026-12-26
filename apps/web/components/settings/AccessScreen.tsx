"use client";

import { useRef } from "react";
import { Note } from "@/components/ui/Note";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { SheetFoot } from "@/components/ui/TitleBlock";
import { useAudit, useGrants } from "@/lib/api/hooks/access";
import { useProject } from "@/lib/api/hooks/projects";
import { ago, withArticle } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { now } from "@/lib/now";
import { AddAccess } from "./AddAccess";
import { AgentKeys } from "./AgentKeys";
import { GrantsTable } from "./GrantsTable";

const ROLES = [
  {
    name: "Viewer",
    text: "Reads scans, estimates, scenarios and definitions. Can try changes in the workspace without saving them.",
  },
  {
    name: "Editor",
    text: "Everything a viewer can, plus uploads scans, saves scenarios, edits definitions and imports benchmark results.",
  },
  {
    name: "Maintainer",
    text: "Everything an editor can, plus project settings, access, agent keys and deleting scans.",
  },
];

/** Project access grants and agent keys. Only maintainers reach the controls. */
export function AccessScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const allowed = p?.my_permissions.includes("project.access.manage") ?? false;
  const grants = useGrants(allowed ? p?.id : undefined);
  const audit = useAudit(allowed ? p?.id : undefined);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        eyebrow={`project · ${slug}`}
        title="Access and agent keys"
        lede={`Who can see and change ${p?.name ?? slug}, and which agents can send it scans.`}
      />
      <QueryState query={project} what="the project">
        {p && !allowed ? (
          <Note className="max-w-2xl">
            You need maintainer access to manage who can use {p.name} and its agent keys. You are{" "}
            {withArticle(p.my_role)}. Ask a maintainer, or an organisation owner or admin.
          </Note>
        ) : null}
        {p && allowed ? (
          <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_280px]">
            <section aria-labelledby="access-heading" className="sheet min-w-0" data-settle>
              <header className="flex flex-wrap items-center gap-2.5 border-b border-line px-[18px] py-3.5">
                <h2 id="access-heading" className="text-h3 font-semibold">
                  Who can use this project
                </h2>
                <span className="crumb-pill">{grants.data?.length ?? 0}</span>
                <span className="flex-1" />
                <p className="text-caption text-ink-3">
                  viewer reads · editor changes scenarios · maintainer also manages access
                </p>
              </header>
              <div className="border-b border-line px-[18px] py-4">
                <AddAccess projectId={p.id} />
              </div>
              <QueryState query={grants} what="access grants">
                <GrantsTable projectId={p.id} grants={grants.data ?? []} />
              </QueryState>
            </section>
            <div className="min-w-0 xl:col-span-2">
              <AgentKeys projectId={p.id} projectName={p.name} />
            </div>
            <section
              aria-labelledby="changes-heading"
              className="sheet min-w-0 xl:col-span-2"
              data-settle
            >
              <header className="flex items-center gap-2.5 border-b border-line px-[18px] py-3.5">
                <h2 id="changes-heading" className="text-h3 font-semibold">
                  Recent changes
                </h2>
                <span className="flex-1" />
                <span className="text-caption text-ink-3">From the audit log</span>
              </header>
              {audit.data?.length === 0 ? (
                <p className="px-[18px] py-4 text-caption text-ink-3">
                  No changes recorded yet. Grants and agent key changes appear here.
                </p>
              ) : null}
              <ul className="flex flex-col">
                {(audit.data ?? []).map((a) => (
                  <li
                    key={a.id}
                    className="flex items-baseline justify-between gap-3 border-t border-line px-[18px] py-2.5 first:border-t-0"
                  >
                    <span className="text-caption">
                      <code className="text-ink">{a.action}</code> {a.target}
                    </span>
                    <span className="text-caption text-ink-3">
                      {a.actor}, {ago(a.at, now())}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
            <aside
              aria-label="Roles"
              className="sheet p-5 xl:col-start-2 xl:row-start-1"
              data-settle
            >
              <h2 className="text-h3 font-semibold">What each role can do</h2>
              <dl className="mt-3 flex flex-col gap-3">
                {ROLES.map((r) => (
                  <div key={r.name}>
                    <dt className="font-semibold text-ink">{r.name}</dt>
                    <dd className="text-caption text-ink-2">{r.text}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-4 border-t border-line pt-3 text-caption text-ink-3">
                People without access to this project get &ldquo;not found&rdquo;, so its name stays
                private.
              </p>
            </aside>
          </div>
        ) : null}
      </QueryState>
      <SheetFoot sheet="11" title="Access" extra={[{ k: "ref", v: slug }]} />
    </main>
  );
}
