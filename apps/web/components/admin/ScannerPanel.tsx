"use client";

import { useState } from "react";
import { NewKeyNotice } from "@/components/agent/NewKeyNotice";
import { SCANNER_DOCS } from "@/components/security/SecurityScreen";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import type { ScannerKey } from "@/lib/api/admin-source";
import { useCreateScannerKey, useRevokeScannerKey, useScannerKeys } from "@/lib/api/hooks/admin";
import { ago, shortDate } from "@/lib/format";
import { now } from "@/lib/now";
import { toast } from "@/lib/toast";

const works = (key: ScannerKey) => !key.revoked_at && Date.parse(key.expires_at) > now().getTime();

/** The keys with which one scanner reads the clouds of every project. */
export function ScannerPanel() {
  const keys = useScannerKeys();
  const create = useCreateScannerKey();
  const revoke = useRevokeScannerKey();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [asked, setAsked] = useState<string | null>(null);
  const live = (keys.data ?? []).filter(works);
  const made = create.data;
  return (
    <Panel
      title="The cloud scanner"
      description="One scanner next to the server reads the clouds for the security map. With a key from here it serves every project that has a sign-in on its Security page, and uses that sign-in and nothing else."
      actions={
        <a href={SCANNER_DOCS} className="btn sm no-underline" rel="noreferrer" target="_blank">
          How to set it up
        </a>
      }
    >
      <div className="flex flex-col gap-4">
        <QueryState query={keys} what="the scanner keys">
          {live.length ? (
            <ul className="border-t border-line">
              {live.map((key) => (
                <li
                  key={key.id}
                  className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line py-2.5"
                >
                  <span className="min-w-0 flex-1 basis-56">
                    <span className="font-medium">{key.name}</span>{" "}
                    <code className="text-caption text-ink-3">{key.prefix}</code>
                    <span className="block text-caption text-ink-3">
                      Expires {shortDate(key.expires_at)}
                    </span>
                  </span>
                  <Badge tone={key.last_used_at ? "low" : "neutral"} dashed={!key.last_used_at} dot>
                    {key.last_used_at ? `asked ${ago(key.last_used_at, now())}` : "never used"}
                  </Badge>
                  <Button
                    size="sm"
                    variant={asked === key.id ? "danger" : "secondary"}
                    disabled={revoke.isPending}
                    aria-label={`${asked === key.id ? "Really revoke" : "Revoke"} ${key.name}`}
                    onClick={() => {
                      if (asked !== key.id) {
                        setAsked(key.id);
                        return;
                      }
                      revoke.mutate(key.id, {
                        onSettled: () => {
                          setAsked(null);
                        },
                        onError: (e) => {
                          toast({ title: e.message, tone: "err" });
                        },
                      });
                    }}
                  >
                    {asked === key.id ? "Really revoke" : "Revoke"}
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-ink-2">There is no key yet. One is enough for all projects.</p>
          )}
        </QueryState>
        {made ? (
          <NewKeyNotice
            created={{
              name: made.key.name,
              key: made.token,
              expires_at: made.key.expires_at,
              scopes: made.key.scopes,
            }}
          />
        ) : null}
        <form
          noValidate
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) {
              setError("Give it a name, for example homelab.");
              return;
            }
            create.mutate(name.trim(), {
              onSuccess: () => {
                setName("");
              },
            });
          }}
        >
          <Field label="New key" error={error} className="min-w-0 flex-1 basis-56">
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={name}
                placeholder="homelab"
                maxLength={100}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setName(e.target.value);
                  setError(undefined);
                }}
              />
            )}
          </Field>
          <Button type="submit" variant="primary" pending={create.isPending}>
            Create key
          </Button>
        </form>
        <ErrorNote error={create.error} />
      </div>
    </Panel>
  );
}
