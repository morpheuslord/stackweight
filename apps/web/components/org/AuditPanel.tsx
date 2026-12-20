"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { useMembers, useOrgAudit } from "@/lib/api/hooks/org";
import { displayName } from "@/lib/api/people";
import type { AuditFilter, Member, ServerAuditEvent } from "@/lib/api/types";
import { td, th } from "./shared";

/** Actions the server records today, for the action filter (it matches exactly). */
export const AUDIT_ACTIONS = [
  "org.created",
  "org.updated",
  "org.member.added",
  "org.member.role_changed",
  "org.member.removed",
  "invite.created",
  "invite.accepted",
  "invite.deleted",
  "team.created",
  "team.updated",
  "team.deleted",
  "team.member.added",
  "team.member.removed",
  "project.created",
  "project.updated",
  "project.deleted",
  "project.grants.replaced",
  "project.grant.removed",
  "agent_key.created",
  "agent_key.revoked",
] as const;

const PAGE = 50;

const stamp = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** A short reading of an event's target: a name, email or key prefix from its data. */
export function describeTarget(event: ServerAuditEvent, members: Member[]): string {
  const data = event.data as Record<string, unknown>;
  for (const key of ["name", "email", "prefix", "slug"]) {
    const value = data[key];
    if (typeof value === "string") return value;
  }
  if (event.target_type === "user" && event.target_id) {
    const m = members.find((x) => x.user_id === event.target_id);
    if (m) return displayName(m);
  }
  return event.target_type;
}

function actorOf(event: ServerAuditEvent, members: Member[]): string {
  if (event.actor_type !== "user") return event.actor_type.replace("_", " ");
  const m = members.find((x) => x.user_id === event.actor_id);
  return m ? displayName(m) : "A former member";
}

/** The organisation's audit log, newest first, filtered by who acted and what they did. */
export function AuditPanel({ orgId }: { orgId: string }) {
  const members = useMembers(orgId);
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [before, setBefore] = useState<string | undefined>();
  const filter: AuditFilter = {
    limit: PAGE,
    ...(actor ? { actor_id: actor } : {}),
    ...(action ? { action } : {}),
    ...(before ? { before } : {}),
  };
  const audit = useOrgAudit(orgId, filter);
  const people = members.data ?? [];
  const events = audit.data ?? [];
  const last = events.at(-1);

  return (
    <section aria-labelledby="audit-heading" className="flex flex-col gap-4">
      <h2 id="audit-heading" className="type-heading text-h1">
        Audit log
      </h2>
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Who" className="w-[240px]">
          {({ id }) => (
            <Select
              id={id}
              value={actor}
              onChange={(e) => {
                setActor(e.target.value);
                setBefore(undefined);
              }}
            >
              <option value="">Anyone</option>
              {people.map((m) => (
                <option key={m.user_id} value={m.user_id}>
                  {displayName(m)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Action" className="w-[240px]">
          {({ id }) => (
            <Select
              id={id}
              value={action}
              onChange={(e) => {
                setAction(e.target.value);
                setBefore(undefined);
              }}
            >
              <option value="">Any action</option>
              {AUDIT_ACTIONS.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      <QueryState
        query={audit}
        what="the audit log"
        empty={events.length === 0 ? "No events match these filters." : null}
      >
        <div className="overflow-x-auto rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[720px] text-body">
            <caption className="sr-only">Audit events, newest first</caption>
            <thead>
              <tr className="border-b border-line text-left text-caption text-ink-3">
                <th scope="col" className={th}>
                  When
                </th>
                <th scope="col" className={th}>
                  Who
                </th>
                <th scope="col" className={th}>
                  Action
                </th>
                <th scope="col" className={th}>
                  Target
                </th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id} className="border-b border-line last:border-b-0">
                  <td className={`${td} type-figure text-caption whitespace-nowrap text-ink-2`}>
                    {stamp(e.at)}
                  </td>
                  <td className={td}>{actorOf(e, people)}</td>
                  <td className={td}>
                    <code className="text-caption text-ink">{e.action}</code>
                  </td>
                  <td className={`${td} text-ink-2`}>{describeTarget(e, people)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </QueryState>
      <div className="flex gap-2">
        {before ? (
          <Button
            size="sm"
            onClick={() => {
              setBefore(undefined);
            }}
          >
            Newest
          </Button>
        ) : null}
        {last && events.length === PAGE ? (
          <Button
            size="sm"
            onClick={() => {
              setBefore(last.at);
            }}
          >
            Older events
          </Button>
        ) : null}
      </div>
    </section>
  );
}
