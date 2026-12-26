"use client";

import { useState } from "react";
import { actorOf } from "@/components/org/AuditPanel";
import { Button } from "@/components/ui/Button";
import { Field, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useInstanceAudit } from "@/lib/api/hooks/admin";

const PAGE = 50;

/** Families of instance events the server records. */
export const INSTANCE_FAMILIES = [
  { value: "", label: "Every kind" },
  { value: "instance.", label: "Administration" },
  { value: "user.,password_reset.,device.", label: "Sign-in and passwords" },
  { value: "agent_key.", label: "Terminals' keys" },
  { value: "instance.mail.", label: "Mail" },
  { value: "pricing.", label: "Pricing" },
] as const;

const stamp = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** Events that belong to no organisation, newest first. */
export function InstanceAuditPanel() {
  const [prefix, setPrefix] = useState("");
  const [pages, setPages] = useState<string[]>([]);
  const audit = useInstanceAudit(prefix, pages.at(-1), PAGE);
  const events = audit.data ?? [];
  const last = events.at(-1);

  return (
    <section aria-labelledby="instance-audit-heading" className="flex flex-col gap-4">
      <h2 id="instance-audit-heading" className="sr-only">
        Instance audit log
      </h2>
      <div className="sheet flex flex-wrap items-end gap-2.5 p-[18px]">
        <Field label="Kind" className="w-[220px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={prefix}
              onChange={(e) => {
                setPrefix(e.target.value);
                setPages([]);
              }}
            >
              {INSTANCE_FAMILIES.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <p className="pb-1.5 text-caption text-ink-3">
          Organisation events are in each organisation&apos;s own audit log.
        </p>
      </div>
      <QueryState
        query={audit}
        what="the instance audit log"
        empty={events.length === 0 ? "No events of this kind yet." : null}
      >
        <ScrollBox label="Instance events" className="sheet">
          <table className="sw-table compact min-w-[760px]">
            <caption className="sr-only">Instance events, newest first</caption>
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Who</th>
                <th scope="col">Action</th>
                <th scope="col">From</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => {
                const who = actorOf(e, []);
                return (
                  <tr key={e.id}>
                    <td className="fig whitespace-nowrap text-ink-2">{stamp(e.at)}</td>
                    <td>
                      <span className="block">{who.name}</span>
                      {who.email && who.email !== who.name ? (
                        <span className="mono block text-caption text-ink-3">{who.email}</span>
                      ) : null}
                    </td>
                    <td>
                      <code className="mono text-caption text-ink">{e.action}</code>
                    </td>
                    <td className="mono text-caption text-ink-3">{e.ip ?? "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollBox>
      </QueryState>
      <nav aria-label="Instance audit pages" className="flex items-center gap-2">
        <Button
          size="sm"
          disabled={pages.length === 0}
          onClick={() => {
            setPages((p) => p.slice(0, -1));
          }}
        >
          Newer events
        </Button>
        <Button
          size="sm"
          disabled={!last || events.length < PAGE}
          onClick={() => {
            if (last) setPages((p) => [...p, last.id]);
          }}
        >
          Older events
        </Button>
      </nav>
    </section>
  );
}
