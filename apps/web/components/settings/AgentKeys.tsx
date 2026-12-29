"use client";

import { KeyRound, Trash2 } from "lucide-react";
import { useState } from "react";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import {
  useAgentKeys,
  useCreateAgentKey,
  useRevokeAgentKey,
  useStopChanges,
} from "@/lib/api/hooks/access";
import type { AgentKeyScope } from "@/lib/api/types";
import { ago, shortDate } from "@/lib/format";
import { now } from "@/lib/now";

const NAME = /^[a-z0-9][a-z0-9-]{1,39}$/;
const EXPIRY = [30, 90, 180, 365];

/** The scopes a key can hold, in the order the dialog lists them. */
export const SCOPES: {
  id: AgentKeyScope;
  label: string;
  detail: string;
  short: string;
  /** Only a signed-in person's terminal can have it, never a key made here. */
  personal?: true;
}[] = [
  {
    id: "scan.submit",
    label: "Send scans",
    detail: "Upload a stack read on the agent’s machine.",
    short: "sends scans",
  },
  {
    id: "results.read",
    label: "Read results",
    detail: "Let CI fail a build when cost or load crosses a limit. Read only, this project only.",
    short: "reads results",
  },
  {
    id: "scans.manage",
    label: "Manage scans",
    detail: "Rename and delete this project's scans from the command line. Nothing else.",
    short: "manages scans",
  },
  {
    id: "history.write",
    label: "Change the history",
    detail: "Start, merge and tag branches, and bring earlier scans back.",
    short: "changes the history",
  },
  {
    id: "security.scan",
    label: "Read the cloud",
    detail: "For the cloud scanner of the security map. It takes scans and sends what it read.",
    short: "reads the cloud",
  },
  {
    id: "project.settings",
    label: "Change the project",
    detail: "Its name, settings and deployments, and which scan is live.",
    short: "changes the project",
    personal: true,
  },
];

/** "sends scans, reads results and manages scans", in the dialog's order. */
export function describeScopes(scopes: AgentKeyScope[]): string {
  const parts = SCOPES.filter((s) => scopes.includes(s.id)).map((s) => s.short);
  if (!parts.length) return "nothing";
  return parts.length === 1
    ? (parts[0] ?? "")
    : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1] ?? ""}`;
}

const inDays = (days: number) =>
  new Date(now().getTime() + days * 86_400_000).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });

/** Keys that send scans to this project and, when allowed, read its results. */
export function AgentKeys({ projectId, projectName }: { projectId: string; projectName?: string }) {
  const keys = useAgentKeys(projectId);
  const create = useCreateAgentKey(projectId);
  const revoke = useRevokeAgentKey(projectId);
  const stop = useStopChanges(projectId);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const [scopes, setScopes] = useState<AgentKeyScope[]>(["scan.submit"]);
  const [error, setError] = useState<string | undefined>();
  const [scopeError, setScopeError] = useState<string | undefined>();
  const [confirming, setConfirming] = useState<string | null>(null);
  const list = keys.data ?? [];
  return (
    <section aria-labelledby="keys-heading" className="sheet overflow-hidden" data-settle>
      <header className="flex flex-wrap items-center gap-2.5 border-b border-line px-[18px] py-3.5">
        <h2 id="keys-heading" className="text-h3 font-semibold">
          Agent keys
        </h2>
        <span className="crumb-pill">{list.length}</span>
        <p className="text-caption text-ink-3">
          A key works on this project only. It sends scans, and reads results only when you allow
          it.
        </p>
        <span className="flex-1" />
        <Dialog
          open={open}
          onOpenChange={(o) => {
            setOpen(o);
            if (!o) {
              setName("");
              setScopes(["scan.submit"]);
              setError(undefined);
              setScopeError(undefined);
              create.reset();
            }
          }}
        >
          <DialogTrigger asChild>
            <Button size="sm">
              <KeyRound aria-hidden size={13} />
              New key
            </Button>
          </DialogTrigger>
          <DialogContent
            title="Create an agent key"
            description={`The agent uses it to send scans to ${projectName ?? "this project"}. You see the key once, right after you create it.`}
          >
            {create.data ? (
              <div className="flex flex-col gap-4">
                <NewKeyNotice created={create.data} />
                <Button
                  variant="primary"
                  className="self-end"
                  onClick={() => {
                    setOpen(false);
                    setName("");
                    create.reset();
                  }}
                >
                  Done
                </Button>
              </div>
            ) : (
              <form
                noValidate
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  const badName = !NAME.test(name);
                  if (badName)
                    setError(
                      "Use 2 to 40 lowercase letters, digits or hyphens, for example ci-runner.",
                    );
                  if (scopes.length === 0)
                    setScopeError("Choose at least one thing the key may do.");
                  if (badName || scopes.length === 0) return;
                  create.mutate({ name, days, scopes });
                }}
              >
                <Field
                  label="New key name"
                  hint="Shown in scan history as the source of each scan."
                  error={error}
                >
                  {({ id, describedBy, invalid }) => (
                    <Input
                      id={id}
                      value={name}
                      autoFocus
                      placeholder="staging-runner"
                      aria-describedby={describedBy}
                      aria-invalid={invalid}
                      onChange={(e) => {
                        setName(e.target.value);
                        setError(undefined);
                      }}
                    />
                  )}
                </Field>
                <Field label="Expires">
                  {({ id }) => (
                    <Select
                      id={id}
                      value={days}
                      onChange={(e) => {
                        setDays(Number(e.target.value));
                      }}
                    >
                      {EXPIRY.map((d) => (
                        <option key={d} value={d}>
                          In {d} days, {inDays(d)}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <fieldset
                  className="field"
                  aria-describedby={scopeError ? "scope-error" : undefined}
                >
                  <legend className="field-label">Allowed to</legend>
                  <div className="flex flex-col gap-2">
                    {SCOPES.filter((s) => !s.personal).map((scope) => {
                      const on = scopes.includes(scope.id);
                      return (
                        <label
                          key={scope.id}
                          className={`flex cursor-pointer items-start gap-3 rounded-control border px-3.5 py-3 ${on ? "border-ink" : "border-line-2"}`}
                        >
                          <input
                            type="checkbox"
                            className="checkbox mt-0.5"
                            checked={on}
                            onChange={(e) => {
                              setScopeError(undefined);
                              setScopes((all) =>
                                e.target.checked
                                  ? SCOPES.map((s) => s.id).filter(
                                      (id) => id === scope.id || all.includes(id),
                                    )
                                  : all.filter((id) => id !== scope.id),
                              );
                            }}
                          />
                          <span>
                            <span className="block font-medium">{scope.label}</span>
                            <span className="block text-caption text-ink-3">{scope.detail}</span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                  {scopeError ? (
                    <p
                      id="scope-error"
                      role="alert"
                      className="text-caption font-medium text-error"
                    >
                      {scopeError}
                    </p>
                  ) : null}
                </fieldset>
                <ErrorNote error={create.error} />
                <div className="flex justify-end gap-2 border-t border-line pt-4">
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setOpen(false);
                    }}
                  >
                    Cancel
                  </Button>
                  <Button type="submit" variant="primary" pending={create.isPending}>
                    <KeyRound aria-hidden size={13} />
                    Create key
                  </Button>
                </div>
              </form>
            )}
          </DialogContent>
        </Dialog>
      </header>
      <ErrorNote error={revoke.error ?? stop.error} />
      {list.length ? (
        <div
          className="relative overflow-x-auto"
          tabIndex={0}
          role="region"
          aria-label="Agent keys, table"
        >
          <table className="sw-table compact min-w-[820px]">
            <caption className="sr-only">Agent keys</caption>
            <thead>
              <tr>
                {["Name", "Key", "Allowed to", "Status", "Expires", "Last used", "Created by"].map(
                  (h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ),
                )}
                <th scope="col">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((k) => {
                const expired = !k.revoked_at && new Date(k.expires_at) < now();
                return (
                  <tr key={k.id} className={k.revoked_at || expired ? "text-ink-3" : ""}>
                    <th scope="row" className="font-mono text-[12.5px] whitespace-nowrap">
                      {k.name}
                    </th>
                    <td className="font-mono text-[12px]">{k.prefix}…</td>
                    <td>
                      <ul
                        className="flex min-w-[180px] flex-wrap gap-1 py-2"
                        aria-label={`${k.name} ${describeScopes(k.scopes)}`}
                      >
                        {SCOPES.filter((s) => k.scopes.includes(s.id)).map((s) => (
                          <li key={s.id}>
                            <Badge>{s.label}</Badge>
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td>
                      {k.revoked_at ? (
                        <Badge>Revoked {shortDate(k.revoked_at)}</Badge>
                      ) : expired ? (
                        <Badge tone="mid">expired</Badge>
                      ) : (
                        <Badge tone="low" dot>
                          active
                        </Badge>
                      )}
                    </td>
                    <td className="fig">{shortDate(k.expires_at)}</td>
                    <td>
                      {k.last_used_at ? (
                        <>
                          <span className="block">{ago(k.last_used_at, now())}</span>
                          <span className="block font-mono text-[11px] text-ink-3">
                            {k.last_used_ip ?? ""}
                          </span>
                        </>
                      ) : (
                        "Never"
                      )}
                    </td>
                    <td>{k.created_by}</td>
                    <td className="text-right whitespace-nowrap">
                      {k.revoked_at ? null : k.personal && k.scopes.includes("project.settings") ? (
                        <Button
                          size="sm"
                          title="It goes on sending and reading scans. This counts for every project of its owner."
                          aria-label={`Stop its changes: ${k.name}`}
                          pending={stop.isPending && stop.variables === k.id}
                          onClick={() => {
                            stop.mutate(k.id);
                          }}
                        >
                          Stop its changes
                        </Button>
                      ) : k.personal ? (
                        <span className="text-caption text-ink-3">Ended in their account</span>
                      ) : confirming === k.id ? (
                        <span className="inline-flex gap-1.5">
                          <Button
                            size="sm"
                            variant="danger"
                            onClick={() => {
                              revoke.mutate(k.id);
                              setConfirming(null);
                            }}
                          >
                            Revoke {k.name}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setConfirming(null);
                            }}
                          >
                            Keep key
                          </Button>
                        </span>
                      ) : (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => {
                            setConfirming(k.id);
                          }}
                        >
                          <Trash2 aria-hidden size={12} />
                          Revoke
                        </Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="px-5 py-5 text-control text-ink-2">
          No keys yet. People sign in with <code>stackweight login</code>; a key is for CI.
        </p>
      )}
    </section>
  );
}
