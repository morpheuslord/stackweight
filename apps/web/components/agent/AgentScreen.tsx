"use client";

import { BookOpen } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { Mark } from "@/components/history/parts";
import { AgentKeys } from "@/components/settings/AgentKeys";
import { CopyButton } from "@/components/ui/CopyButton";
import { PageHead } from "@/components/ui/PageHead";
import { QueryState } from "@/components/ui/QueryState";
import { Switch } from "@/components/ui/Switch";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { useProject, useUpdateProjectSettings } from "@/lib/api/hooks/projects";
import type { Project } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { useSettle } from "@/lib/motion";
import { now } from "@/lib/now";
import { toast } from "@/lib/toast";
import { useOrigin } from "@/lib/useOrigin";
import { PullRequests } from "./PullRequests";
import { LESSONS, LIKE_GIT, Session } from "./terminal";

/** How to connect a repo: three commands, what they send, how to sign in, and the keys. */
export function AgentScreen({ org, slug }: { org: string; slug: string }) {
  const project = useProject(org, slug);
  const p = project.data;
  const [at, setAt] = useState(LESSONS[0]?.id ?? "connect");
  const origin = useOrigin();
  const lesson = LESSONS.find((l) => l.id === at) ?? LESSONS[0];
  const commands = (lesson?.commands ?? "").replace("ORIGIN", origin).replace("PROJECT", slug);
  const ref = useRef<HTMLElement>(null);
  useSettle(ref, [Boolean(p)]);
  return (
    <main id="main" ref={ref} className="page">
      <PageHead
        title="Connect a repo"
        lede="Three commands: scan, define, push. History and branches work as in git, and your own git is left alone."
        actions={
          <a
            href="https://morpheuslord.github.io/stackweight/getting-started/agent/"
            className="btn no-underline"
            rel="noreferrer"
            target="_blank"
          >
            <BookOpen aria-hidden size={14} /> Agent docs
          </a>
        }
      />
      <QueryState query={project} what="the project" rows={6}>
        <div className="hx-install" data-settle>
          <span>
            Install it with <code>pip install stackweight</code>
          </span>
          <CopyButton text="pip install stackweight" label="Copy" size="sm" variant="ghost" />
          <span className="flex-1" />
          <span className="text-caption text-ink-3">
            {p?.last_agent_contact
              ? `Last heard from ${p.last_agent_contact.key_name} ${ago(p.last_agent_contact.at, now())}`
              : "No agent has sent anything yet"}
          </span>
        </div>
        <Tabs
          idBase="agent"
          label="Steps"
          variant="chips"
          className="mt-4"
          items={LESSONS.map((l) => ({ id: l.id, label: l.title }))}
          value={at}
          onChange={setAt}
        />
        <section
          className="sheet mt-4"
          role="tabpanel"
          id={panelId("agent", at)}
          aria-labelledby={tabId("agent", at)}
          data-settle
        >
          <div className="flex flex-wrap items-center gap-3 px-5 py-3">
            <div className="flex-1 basis-72">
              <p className="text-body">{lesson?.say}</p>
              <p className="mt-0.5 text-caption text-ink-3">
                An example: the photo shop of the agent docs, not this project.
              </p>
            </div>
            <CopyButton text={commands} label="Copy the commands" size="sm" />
          </div>
          <div className="hx-term" tabIndex={0} role="region" aria-label="Terminal example">
            <Session text={lesson?.session ?? ""} />
          </div>
        </section>
        <div className="hx-two">
          <div className="hx-col">
            {p ? <WhatIsSent org={org} slug={slug} project={p} /> : null}
            <section className="sheet hx-pad" data-settle>
              <h2>The .stackweight folder</h2>
              <dl className="hx-pairs">
                {[
                  ["project", "name, server and deployments"],
                  ["load", "what your users do"],
                  ["overlaps", "which deployment counts what two declare, once you said so"],
                  ["history/", "the scans on this machine; git leaves it out"],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt>
                      <code>{k}</code>
                    </dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 text-caption text-ink-3">
                Commit it to git, so that your team and your builds use the same settings. No
                password or key is stored in it.
              </p>
            </section>
          </div>
          <div className="hx-col">
            <section className="sheet hx-pad" data-settle>
              <h2>Ways to sign in</h2>
              <dl className="hx-pairs">
                <div>
                  <dt>In the browser</dt>
                  <dd>
                    <code>stackweight login</code> opens this site. You sign in as always, second
                    step included, and type the code it shows. Best on a laptop. With{" "}
                    <code>--allow-changes</code> it may also change projects, where you may.
                  </dd>
                </div>
                <div>
                  <dt>With a short code</dt>
                  <dd>
                    <code>stackweight login --code</code>, for a machine with no browser. It shows a
                    code, and you type it at{" "}
                    <Link className="link" href="/activate">
                      /activate
                    </Link>{" "}
                    on any device.
                  </dd>
                </div>
                <div>
                  <dt>With a project key</dt>
                  <dd>
                    For CI. Put it in <code>STACKWEIGHT_AGENT_KEY</code> and this site&apos;s
                    address in <code>STACKWEIGHT_AGENT_URL</code>. It works on this project only,
                    and you choose what it may do.
                  </dd>
                </div>
              </dl>
            </section>
            <section className="sheet hx-pad" data-settle>
              <h2>When you want more, it&apos;s like git</h2>
              <dl className="hx-pairs">
                {LIKE_GIT.map(([k, v]) => (
                  <div key={k}>
                    <dt>
                      <code>{k}</code>
                    </dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
            </section>
          </div>
        </div>
        <PullRequests />
        {p?.my_permissions.includes("agentkey.manage") ? (
          <div className="mt-[18px]">
            <AgentKeys projectId={p.id} projectName={p.name} />
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}

function WhatIsSent({ org, slug, project: p }: { org: string; slug: string; project: Project }) {
  const save = useUpdateProjectSettings(org, slug, p.id);
  const can = p.my_permissions.includes("project.settings.update");
  const on = p.settings.accept_agent_code;
  return (
    <section className="sheet hx-pad" data-settle>
      <h2>What a push sends</h2>
      <ul className="hx-sent">
        <li>
          <Mark kind="add" hidden />
          <span>
            <b>Sent</b>
            Resources and their settings, the links between them, the message, branch and author,
            file names with line numbers, and your load definition.
          </span>
        </li>
        <li>
          <Mark kind="remove" hidden />
          <span>
            <b>{on ? "Never sent" : "Stays on your machine"}</b>
            {on
              ? "Variable files, state files, and anything marked sensitive."
              : "The code itself, comments, variable files, and anything marked sensitive. The scan happens on your machine."}
          </span>
        </li>
      </ul>
      <div className="mt-4 border-t border-line pt-3.5">
        <Switch
          label="Also accept the code files"
          checked={on}
          disabled={!can || save.isPending}
          onChange={(next) => {
            save.mutate(
              { accept_agent_code: next },
              {
                onSuccess: () => {
                  toast({
                    title: next
                      ? "Pushes may carry the code files now"
                      : "Pushes carry no code any more",
                    tone: "ok",
                  });
                },
                onError: (e) => {
                  toast({ title: e.message, tone: "err" });
                },
              },
            );
          }}
        />
        <p className="mt-1.5 text-caption text-ink-3">
          Off unless a maintainer turns it on. Then <code>stackweight push --with-code</code> sends
          them, and Compare shows your real lines instead of rebuilt ones.
        </p>
      </div>
    </section>
  );
}
