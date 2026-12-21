"use client";

import Link from "next/link";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { useAudit, useGrants } from "@/lib/api/hooks/access";
import { useProject } from "@/lib/api/hooks/projects";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";
import { AddAccess } from "./AddAccess";
import { AgentKeys } from "./AgentKeys";
import { GrantsTable } from "./GrantsTable";
import { ProjectSettingsForm } from "./ProjectSettingsForm";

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
  return (
    <main id="main" className="mx-auto w-full max-w-[1180px] px-6 py-8">
      <QueryState query={project} what="the project">
        {p && !allowed ? (
          <div className="max-w-xl rounded-panel border border-line bg-surface p-6">
            <h1 className="type-heading text-h1">Access and agent keys</h1>
            <p className="mt-2 text-ink-2">
              You need maintainer access to manage who can use {p.name} and its agent keys. You are
              a {p.my_role}. Ask a maintainer, or an organisation owner or admin.
            </p>
          </div>
        ) : null}
        {p && !allowed ? (
          <section
            aria-labelledby="settings-heading"
            className="mt-8 flex max-w-3xl flex-col gap-3"
          >
            <h2 id="settings-heading" className="type-heading text-h1">
              Estimates and uploads
            </h2>
            <ProjectSettingsForm key={JSON.stringify(p.settings)} org={org} project={p} />
          </section>
        ) : null}
        {p && allowed ? (
          <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_300px]">
            <div className="flex min-w-0 flex-col gap-8">
              <section aria-labelledby="access-heading" className="flex flex-col gap-3">
                <h1 id="access-heading" className="type-heading text-display leading-none">
                  Who can use this project
                </h1>
                <p className="max-w-[70ch] text-ink-2">
                  Organisation owners and admins are maintainers on every project. Everyone else
                  needs a grant here, directly or through a team.
                </p>
                <AddAccess projectId={p.id} />
                <QueryState query={grants} what="access grants">
                  <GrantsTable projectId={p.id} grants={grants.data ?? []} />
                </QueryState>
              </section>
              <section aria-labelledby="settings-heading" className="flex flex-col gap-3">
                <h2 id="settings-heading" className="type-heading text-h1">
                  Estimates and uploads
                </h2>
                <p className="max-w-[70ch] text-ink-2">
                  Discounts and commitments apply to every scenario in this project.
                </p>
                <ProjectSettingsForm key={JSON.stringify(p.settings)} org={org} project={p} />
              </section>
              <section aria-labelledby="keys-heading" className="flex flex-col gap-3">
                <h2 id="keys-heading" className="type-heading text-h1">
                  Agent keys
                </h2>
                <p className="text-ink-2">
                  A key can submit scans to this project and nothing else. It cannot read results.
                </p>
                <AgentKeys projectId={p.id} />
              </section>
              <Panel
                title="Recent changes"
                actions={<span className="text-caption text-ink-3">From the audit log</span>}
              >
                {audit.data?.length === 0 ? (
                  <p className="text-caption text-ink-3">
                    No changes recorded yet. Grants and agent key changes appear here.
                  </p>
                ) : null}
                <ul className="flex flex-col">
                  {(audit.data ?? []).map((a) => (
                    <li
                      key={a.id}
                      className="flex items-baseline justify-between gap-3 border-t border-line py-2 first:border-t-0"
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
              </Panel>
            </div>
            <aside
              aria-label="Roles"
              className="h-fit rounded-panel border border-line bg-surface p-5 lg:sticky lg:top-[76px]"
            >
              <h2 className="type-heading text-h3">What each role can do</h2>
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
              <Link
                href={`/${org}/p/${slug}`}
                className="mt-3 inline-block text-caption font-medium text-accent underline underline-offset-4"
              >
                Back to {p.name}
              </Link>
            </aside>
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
