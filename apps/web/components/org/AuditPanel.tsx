"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { ScrollBox } from "@/components/ui/ScrollBox";
import { useMembers, useOrgAudit, useOrgAuditActions } from "@/lib/api/hooks/org";
import { displayName } from "@/lib/api/people";
import type { AuditFilter, Member, ServerAuditEvent } from "@/lib/api/types";
import { now } from "@/lib/now";
import { td, th } from "./shared";

export const PAGE = 50;

/** Time ranges for the "Since" filter, in hours back from now. */
export const RANGES = [
  { value: "", label: "Any time", hours: 0 },
  { value: "24h", label: "Last 24 hours", hours: 24 },
  { value: "7d", label: "Last 7 days", hours: 24 * 7 },
  { value: "30d", label: "Last 30 days", hours: 24 * 30 },
  { value: "90d", label: "Last 90 days", hours: 24 * 90 },
] as const;

/** What kind of thing an event touched, for the "Target" filter. */
export const TARGET_TYPES = [
  { value: "organisation", label: "Organisation" },
  { value: "user", label: "Member" },
  { value: "invite", label: "Invitation" },
  { value: "team", label: "Team" },
  { value: "project", label: "Project" },
  { value: "agent_key", label: "Agent key" },
  { value: "scan", label: "Scan" },
  { value: "branch", label: "Branch" },
  { value: "definition_set", label: "Load definition" },
] as const;

const stamp = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

/** The families of recorded actions: "invite." for invite.created and invite.deleted. */
export function actionFamilies(actions: readonly string[]): string[] {
  const out = new Set<string>();
  for (const a of actions) {
    const dot = a.indexOf(".");
    if (dot > 0) out.add(a.slice(0, dot + 1));
  }
  return [...out].sort();
}

/** The ISO time a range starts at, or undefined for any time. */
export function rangeStart(range: string, from: Date = now()): string | undefined {
  const r = RANGES.find((x) => x.value === range);
  if (!r || r.hours === 0) return undefined;
  return new Date(from.getTime() - r.hours * 3_600_000).toISOString();
}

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

/** Who acted: the server's name and email first, then the member list. */
export function actorOf(
  event: ServerAuditEvent,
  members: Member[],
): { name: string; email?: string } {
  const terminal = event.actor_type === "agent_key";
  if (event.actor_type !== "user" && !event.actor_email)
    return { name: event.actor_type.replace("_", " ") };
  if (terminal) {
    // A personal key acts for the person who signed the terminal in.
    return {
      name: `${event.actor_name ?? event.actor_email ?? ""}, from a terminal`,
      ...(event.actor_name && event.actor_email ? { email: event.actor_email } : {}),
    };
  }
  const email = event.actor_email ?? undefined;
  if (event.actor_name)
    return email ? { name: event.actor_name, email } : { name: event.actor_name };
  const m = members.find((x) => x.user_id === event.actor_id);
  if (m) return { name: displayName(m), email: m.email };
  return email ? { name: email } : { name: "A former member" };
}

interface Cursor {
  before: string;
  before_id: string;
}

/** The organisation's audit log, newest first, with filters and paging by event. */
export function AuditPanel({ orgId }: { orgId: string }) {
  const members = useMembers(orgId);
  const actions = useOrgAuditActions(orgId);
  const [actor, setActor] = useState("");
  const [family, setFamily] = useState("");
  const [action, setAction] = useState("");
  const [target, setTarget] = useState("");
  const [range, setRange] = useState("");
  /* Cursors of the pages before this one, so "Newer events" can step back. */
  const [pages, setPages] = useState<Cursor[]>([]);
  const cursor = pages.at(-1);
  const after = useMemo(() => rangeStart(range), [range]);

  const filter: AuditFilter = {
    limit: PAGE,
    ...(actor ? { actor_id: actor } : {}),
    ...(action ? { action } : family ? { action_prefix: family } : {}),
    ...(target ? { target_type: target } : {}),
    ...(after ? { after } : {}),
    ...(cursor ?? {}),
  };
  const audit = useOrgAudit(orgId, filter);
  const people = members.data ?? [];
  const events = audit.data ?? [];
  const last = events.at(-1);
  const known = actions.data ?? [];
  const families = actionFamilies(known);
  const inFamily = family ? known.filter((a) => a.startsWith(family)) : known;
  const filtered = Boolean(actor || family || action || target || range);

  /** Every filter change starts again from the newest page. */
  const change = (set: (v: string) => void) => (v: string) => {
    set(v);
    setPages([]);
  };

  return (
    <section aria-labelledby="audit-heading" className="flex flex-col gap-4">
      <h2 id="audit-heading" className="sr-only">
        Audit log
      </h2>
      <form
        aria-label="Filter the audit log"
        className="sheet flex flex-wrap items-end gap-2.5 p-[18px]"
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <Field label="Who" className="w-[200px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={actor}
              onChange={(e) => {
                change(setActor)(e.target.value);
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
        <Field label="Kind" className="w-[150px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={family}
              onChange={(e) => {
                setAction("");
                change(setFamily)(e.target.value);
              }}
            >
              <option value="">Every kind</option>
              {families.map((f) => (
                <option key={f} value={f}>
                  {f.slice(0, -1).replace("_", " ")}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Action" className="w-[230px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={action}
              onChange={(e) => {
                change(setAction)(e.target.value);
              }}
            >
              <option value="">{family ? `Any ${family}* action` : "Any action"}</option>
              {inFamily.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Target" className="w-[160px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={target}
              onChange={(e) => {
                change(setTarget)(e.target.value);
              }}
            >
              <option value="">Anything</option>
              {TARGET_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Since" className="w-[160px]">
          {({ id }) => (
            <Select
              id={id}
              compact
              value={range}
              onChange={(e) => {
                change(setRange)(e.target.value);
              }}
            >
              {RANGES.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {filtered ? (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setActor("");
              setFamily("");
              setAction("");
              setTarget("");
              setRange("");
              setPages([]);
            }}
          >
            Clear filters
          </Button>
        ) : null}
      </form>
      <QueryState
        query={audit}
        what="the audit log"
        empty={events.length === 0 ? "No events match these filters." : null}
      >
        <ScrollBox label="Audit events" className="sheet">
          <table className="sw-table compact min-w-[820px]">
            <caption className="sr-only">Audit events, newest first</caption>
            <thead>
              <tr>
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
                <th scope="col" className={th}>
                  From
                </th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => {
                const who = actorOf(e, people);
                return (
                  <tr key={e.id}>
                    <td className={`${td} fig whitespace-nowrap text-ink-2`}>{stamp(e.at)}</td>
                    <td className={td}>
                      <span className="block">{who.name}</span>
                      {who.email && who.email !== who.name ? (
                        <span className="mono block text-caption text-ink-3">{who.email}</span>
                      ) : null}
                    </td>
                    <td className={td}>
                      <code className="mono text-caption text-ink">{e.action}</code>
                    </td>
                    <td className={`${td} text-ink-2`}>{describeTarget(e, people)}</td>
                    <td className={`${td} mono text-caption text-ink-3`}>{e.ip ?? "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollBox>
      </QueryState>
      <nav aria-label="Audit log pages" className="flex items-center gap-2">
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
            if (last) setPages((p) => [...p, { before: last.at, before_id: last.id }]);
          }}
        >
          Older events
        </Button>
        <span className="text-caption text-ink-3">
          Page {pages.length + 1}
          {events.length > 0 ? ` · ${events.length} event${events.length === 1 ? "" : "s"}` : ""}
        </span>
      </nav>
    </section>
  );
}
