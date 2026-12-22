"use client";

import { KeyRound, Trash2 } from "lucide-react";
import { useState } from "react";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { useAgentKeys, useCreateAgentKey, useRevokeAgentKey } from "@/lib/api/hooks/access";
import { ago, shortDate } from "@/lib/format";
import { now } from "@/lib/now";

const NAME = /^[a-z0-9][a-z0-9-]{1,39}$/;
const EXPIRY = [30, 90, 180, 365];

const inDays = (days: number) =>
  new Date(now().getTime() + days * 86_400_000).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });

/** Keys that can submit scans to this project and nothing else. */
export function AgentKeys({ projectId, projectName }: { projectId: string; projectName?: string }) {
  const keys = useAgentKeys(projectId);
  const create = useCreateAgentKey(projectId);
  const revoke = useRevokeAgentKey(projectId);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const [error, setError] = useState<string | undefined>();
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
          A key sends scans to this project and nothing else. It cannot read results.
        </p>
        <span className="flex-1" />
        <Dialog
          open={open}
          onOpenChange={(o) => {
            setOpen(o);
            if (!o) {
              setName("");
              setError(undefined);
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
                  if (!NAME.test(name)) {
                    setError(
                      "Use 2 to 40 lowercase letters, digits or hyphens, for example ci-runner.",
                    );
                    return;
                  }
                  create.mutate({ name, days });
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
                <div className="field">
                  <span className="field-label">Allowed to</span>
                  <div className="flex items-start gap-3 rounded-control border border-ink px-3.5 py-3">
                    <input
                      type="checkbox"
                      className="checkbox mt-0.5"
                      checked
                      readOnly
                      disabled
                      aria-label="Send scans"
                    />
                    <span>
                      <span className="block font-medium">Send scans</span>
                      <span className="block text-caption text-ink-3">
                        Upload a stack read on the agent&rsquo;s machine. Agent keys cannot read
                        results.
                      </span>
                    </span>
                  </div>
                </div>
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
      <ErrorNote error={revoke.error} />
      <div className="overflow-x-auto">
        <table className="sw-table compact min-w-[760px]">
          <caption className="sr-only">Agent keys</caption>
          <thead>
            <tr>
              {["Name", "Key", "Status", "Expires", "Last used", "Created by"].map((h) => (
                <th key={h} scope="col">
                  {h}
                </th>
              ))}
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
                  <th scope="row" className="font-mono text-[12.5px]">
                    {k.name}
                  </th>
                  <td className="font-mono text-[12px]">{k.prefix}…</td>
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
                    {k.revoked_at ? null : confirming === k.id ? (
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
    </section>
  );
}
