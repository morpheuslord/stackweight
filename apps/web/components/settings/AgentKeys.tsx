"use client";

import { useState } from "react";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { useAgentKeys, useCreateAgentKey, useRevokeAgentKey } from "@/lib/api/hooks/access";
import { ago, shortDate } from "@/lib/format";
import { now } from "@/lib/now";

/** Keys that can submit scans to this project and nothing else. */
export function AgentKeys({ projectId }: { projectId: string }) {
  const keys = useAgentKeys(projectId);
  const create = useCreateAgentKey(projectId);
  const revoke = useRevokeAgentKey(projectId);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [confirming, setConfirming] = useState<string | null>(null);
  return (
    <div className="flex flex-col gap-3">
      <form
        noValidate
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!/^[a-z0-9][a-z0-9-]{1,39}$/.test(name)) {
            setError("Use 2 to 40 lowercase letters, digits or hyphens, for example ci-runner.");
            return;
          }
          create.mutate(name, {
            onSuccess: () => {
              setName("");
            },
          });
        }}
      >
        <Field label="New key name" error={error} className="w-[260px]">
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              value={name}
              placeholder="laptop-asha"
              aria-describedby={describedBy}
              aria-invalid={invalid}
              onChange={(e) => {
                setName(e.target.value);
                setError(undefined);
              }}
            />
          )}
        </Field>
        <Button type="submit" pending={create.isPending}>
          Create key
        </Button>
      </form>
      <ErrorNote error={create.error ?? revoke.error} />
      {create.data ? <NewKeyNotice created={create.data} /> : null}
      <div className="overflow-x-auto rounded-panel border border-line bg-surface">
        <table className="w-full min-w-[640px] text-body">
          <caption className="sr-only">Agent keys</caption>
          <thead>
            <tr className="border-b border-line text-left text-caption text-ink-3">
              {["Name", "Key", "Expires", "Last used", "Created by"].map((h) => (
                <th key={h} scope="col" className="px-4 py-2.5 font-medium">
                  {h}
                </th>
              ))}
              <th scope="col" className="px-4 py-2.5">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {(keys.data ?? []).map((k) => (
              <tr
                key={k.id}
                className={`border-b border-line last:border-b-0 ${k.revoked_at ? "text-ink-3" : ""}`}
              >
                <th scope="row" className="px-4 py-2.5 text-left font-medium">
                  {k.name}
                </th>
                <td className="px-4 py-2.5 font-mono text-caption">{k.prefix}…</td>
                <td className="px-4 py-2.5 text-caption">
                  {k.revoked_at ? (
                    <span className="font-medium text-band-high">
                      Revoked {shortDate(k.revoked_at)}
                    </span>
                  ) : (
                    shortDate(k.expires_at)
                  )}
                </td>
                <td className="px-4 py-2.5 text-caption">
                  {k.last_used_at
                    ? `${ago(k.last_used_at, now())}, ${k.last_used_ip ?? ""}`
                    : "Never"}
                </td>
                <td className="px-4 py-2.5 text-caption">{k.created_by}</td>
                <td className="px-4 py-2.5 text-right">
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
                      Revoke
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
