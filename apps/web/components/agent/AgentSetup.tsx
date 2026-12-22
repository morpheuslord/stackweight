"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Field, Input } from "@/components/ui/Field";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { useCreateAgentKey } from "@/lib/api/hooks/access";
import type { Project } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";
import { NewKeyNotice } from "./NewKeyNotice";

function commands(projectId: string, origin: string): string {
  return [
    "# install the agent",
    "pip install stackweight",
    "# point it at this server; the key comes from your keyring or the environment",
    `stackweight agent login --url ${origin} --project ${projectId}`,
    "# scan: parses here, sends only the resource list",
    "stackweight agent scan ./infra --var-file prod.tfvars",
  ].join("\n");
}

/** Create a key and copy the commands that scan from a machine or CI runner. */
export function AgentSetup({
  project,
  canManageKeys,
}: {
  project: Project;
  canManageKeys: boolean;
}) {
  const create = useCreateAgentKey(project.id);
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | undefined>();
  const origin =
    typeof window === "undefined" ? "https://stackweight.example" : window.location.origin;
  const text = commands(project.id, origin);

  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    if (!/^[a-z0-9][a-z0-9-]{1,39}$/.test(name)) {
      setError("Use 2 to 40 lowercase letters, digits or hyphens, for example ci-runner.");
      return;
    }
    create.mutate(
      { name },
      {
        onSuccess: () => {
          setNaming(false);
          setName("");
        },
      },
    );
  };

  return (
    <div className="flex flex-col gap-3">
      <p className="max-w-[62ch] text-caption text-ink-2">
        The agent parses on your machine and sends only the resource list, never file contents.
        Check what it would send with <code>--dry-run</code>.
      </p>
      <ErrorNote error={create.error} />
      {create.data ? <NewKeyNotice created={create.data} /> : null}
      {canManageKeys && naming ? (
        <form onSubmit={submit} className="flex items-end gap-2" noValidate>
          <Field label="Key name" error={error} className="flex-1">
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={name}
                autoFocus
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setName(e.target.value);
                  setError(undefined);
                }}
                placeholder="ci-runner"
              />
            )}
          </Field>
          <Button type="submit" variant="primary" pending={create.isPending}>
            Create key
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              setNaming(false);
            }}
          >
            Cancel
          </Button>
        </form>
      ) : null}
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between gap-3">
          <span className="text-caption font-medium text-ink-2">Agent commands</span>
          <CopyButton text={text} label="Copy commands" size="sm" variant="secondary" />
        </div>
        <CodeBlock label="Agent commands">
          {text.split("\n").map((line) => (
            <span
              key={line}
              className={
                line.startsWith("#") ? "block whitespace-pre-wrap text-code-muted" : "block"
              }
            >
              {line}
            </span>
          ))}
        </CodeBlock>
      </div>
      <p className="text-caption text-ink-3">
        {project.last_agent_contact
          ? `Last agent contact: ${project.last_agent_contact.key_name}, ${ago(project.last_agent_contact.at, now())}, Scan ${String(project.last_agent_contact.scan_number)}.`
          : "No agent has sent a scan yet."}{" "}
        Standalone executables for Linux and Windows are published with each release.
      </p>
      {canManageKeys && !naming && !create.data ? (
        <Button
          onClick={() => {
            setNaming(true);
          }}
          className="self-start"
        >
          Create agent key
        </Button>
      ) : null}
    </div>
  );
}
