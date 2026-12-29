"use client";

import { useState } from "react";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Tabs, panelId, tabId } from "@/components/ui/Tabs";
import { CI_FILES } from "@/lib/ci-files";
import { useOrigin } from "@/lib/useOrigin";

/** The file that makes a build say on each pull request what it costs, and why. */
export function PullRequests() {
  const [at, setAt] = useState<string>("github");
  const origin = useOrigin();
  const file = CI_FILES.find((f) => f.id === at) ?? CI_FILES[0];
  if (!file) return null;
  const text = file.text(origin);
  return (
    <section
      id="pull-requests"
      className="sheet hx-pad mt-[18px] min-w-0"
      aria-labelledby="pr-heading"
      data-settle
    >
      <h2 id="pr-heading">Comment on pull requests</h2>
      <p className="mt-1 max-w-[80ch] text-control text-ink-2">
        A build writes one comment with the price, the reasons and what breaks first, and updates it
        every time. A limit or a missing tag turns the check red. This server needs no access to
        your repository.
      </p>
      <Tabs
        idBase="pr"
        label="Where your code is"
        variant="chips"
        className="mt-3"
        items={CI_FILES.map((f) => ({ id: f.id, label: f.title }))}
        value={file.id}
        onChange={setAt}
      />
      <div role="tabpanel" id={panelId("pr", file.id)} aria-labelledby={tabId("pr", file.id)}>
        <ol className="mt-3 list-decimal pl-5 text-control text-ink-2">
          {file.steps.map((step) => (
            <li key={step} className="mt-1 break-words">
              {step}
            </li>
          ))}
        </ol>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <code className="text-caption break-all">{file.path}</code>
          <CopyButton text={text} label="Copy the file" size="sm" />
        </div>
        <CodeBlock label={file.path} className="mt-2 max-h-80 overflow-auto">
          {text}
        </CodeBlock>
        <p className="mt-2 text-caption text-ink-3">
          Put the version you use in place of &lt;version&gt;. Builds of forks get no keys, so only
          their tags are checked.{" "}
          <a
            className="link"
            href="https://morpheuslord.github.io/stackweight/getting-started/pull-requests/"
            rel="noreferrer"
            target="_blank"
          >
            How it works
          </a>
        </p>
      </div>
    </section>
  );
}
