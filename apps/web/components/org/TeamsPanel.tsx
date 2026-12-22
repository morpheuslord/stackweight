"use client";

import { X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import {
  useAddTeamMember,
  useCreateTeam,
  useDeleteTeam,
  useMembers,
  useRemoveTeamMember,
  useRenameTeam,
  useTeams,
} from "@/lib/api/hooks/org";
import { displayName, initialsOf } from "@/lib/api/people";
import type { Member, Team } from "@/lib/api/types";
import { ErrorNote } from "./shared";

function TeamCard({
  orgId,
  team,
  members,
  canManage,
}: {
  orgId: string;
  team: Team;
  members: Member[];
  canManage: boolean;
}) {
  const rename = useRenameTeam(orgId);
  const remove = useDeleteTeam(orgId);
  const addMember = useAddTeamMember(orgId);
  const removeMember = useRemoveTeamMember(orgId);
  const [name, setName] = useState<string | null>(null);
  const [adding, setAdding] = useState("");
  const [confirming, setConfirming] = useState(false);
  const inTeam = members.filter((m) => team.member_ids.includes(m.user_id));
  const outside = members.filter((m) => !team.member_ids.includes(m.user_id));
  const unknown = team.member_ids.length - inTeam.length;

  return (
    <li className="sheet flex flex-col gap-3 p-[18px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {name === null ? (
          <h3 className="text-h3 font-semibold">
            {team.name}{" "}
            <span className="text-caption font-normal text-ink-3">
              {team.member_ids.length} member{team.member_ids.length === 1 ? "" : "s"}
            </span>
          </h3>
        ) : (
          <form
            className="flex items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (!name.trim()) return;
              rename.mutate(
                { teamId: team.id, name: name.trim() },
                {
                  onSuccess: () => {
                    setName(null);
                  },
                },
              );
            }}
          >
            <Field label="Team name" className="w-[220px]">
              {({ id }) => (
                <Input
                  id={id}
                  value={name}
                  autoFocus
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                />
              )}
            </Field>
            <Button type="submit" size="sm" variant="primary" pending={rename.isPending}>
              Save
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setName(null);
              }}
            >
              Cancel
            </Button>
          </form>
        )}
        {canManage && name === null ? (
          <div className="flex items-center gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setName(team.name);
              }}
            >
              Rename
            </Button>
            {confirming ? (
              <>
                <Button
                  size="sm"
                  variant="danger"
                  pending={remove.isPending}
                  onClick={() => {
                    remove.mutate(team.id);
                  }}
                >
                  Delete {team.name}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setConfirming(false);
                  }}
                >
                  Keep
                </Button>
              </>
            ) : (
              <Button
                size="sm"
                variant="danger"
                onClick={() => {
                  setConfirming(true);
                }}
              >
                Delete
              </Button>
            )}
          </div>
        ) : null}
      </div>
      {confirming ? (
        <p className="text-caption text-ink-2">
          Deleting the team also removes the project access granted to it.
        </p>
      ) : null}
      <ul aria-label={`Members of ${team.name}`} className="flex flex-wrap gap-1.5">
        {inTeam.map((m) => (
          <li
            key={m.user_id}
            className="inline-flex items-center gap-1.5 rounded-full border border-line py-0.5 pr-1 pl-0.5 text-caption"
          >
            <span aria-hidden className="avatar size-5 text-[9px]">
              {initialsOf(displayName(m))}
            </span>
            {displayName(m)}
            {canManage ? (
              <button
                type="button"
                aria-label={`Remove ${displayName(m)} from ${team.name}`}
                className="grid size-5 place-items-center rounded-full text-ink-3 hover:bg-surface-3 hover:text-ink"
                onClick={() => {
                  removeMember.mutate({ teamId: team.id, userId: m.user_id });
                }}
              >
                <X aria-hidden size={12} />
              </button>
            ) : null}
          </li>
        ))}
        {unknown > 0 ? (
          <li className="text-caption text-ink-3">and {unknown} you cannot see</li>
        ) : null}
        {team.member_ids.length === 0 ? (
          <li className="text-caption text-ink-3">No members yet.</li>
        ) : null}
      </ul>
      {canManage && outside.length > 0 ? (
        <form
          className="flex items-end gap-2 border-t border-line pt-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!adding) return;
            addMember.mutate(
              { teamId: team.id, userId: adding },
              {
                onSuccess: () => {
                  setAdding("");
                },
              },
            );
          }}
        >
          <Field label={`Add to ${team.name}`} className="w-[260px]">
            {({ id }) => (
              <Select
                id={id}
                value={adding}
                onChange={(e) => {
                  setAdding(e.target.value);
                }}
              >
                <option value="">Choose a member</option>
                {outside.map((m) => (
                  <option key={m.user_id} value={m.user_id}>
                    {displayName(m)} ({m.email})
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Button type="submit" size="sm" disabled={!adding} pending={addMember.isPending}>
            Add
          </Button>
        </form>
      ) : null}
      <ErrorNote error={rename.error ?? remove.error ?? addMember.error ?? removeMember.error} />
    </li>
  );
}

/** Teams group members so a project can be shared with all of them in one grant. */
export function TeamsPanel({ orgId, canManage }: { orgId: string; canManage: boolean }) {
  const teams = useTeams(orgId);
  const members = useMembers(orgId);
  const create = useCreateTeam(orgId);
  const [name, setName] = useState("");
  const list = teams.data ?? [];

  return (
    <section aria-labelledby="teams-heading" className="flex flex-col gap-4">
      <h2 id="teams-heading" className="sr-only">
        Teams
      </h2>
      <p className="max-w-[70ch] text-ink-2">
        Grant a team a role on a project and every member of the team gets it.
      </p>
      {canManage ? (
        <form
          aria-label="Create a team"
          className="sheet flex flex-wrap items-end gap-2.5 p-[18px]"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) return;
            create.mutate(name.trim(), {
              onSuccess: () => {
                setName("");
              },
            });
          }}
        >
          <Field label="New team" className="w-[260px]">
            {({ id }) => (
              <Input
                id={id}
                value={name}
                placeholder="platform"
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Button
            type="submit"
            variant="primary"
            disabled={!name.trim()}
            pending={create.isPending}
          >
            Create team
          </Button>
        </form>
      ) : null}
      <ErrorNote error={create.error} />
      <QueryState
        query={teams}
        what="teams"
        empty={
          list.length === 0
            ? "No teams yet. A team gets project access once, for everyone in it."
            : null
        }
      >
        <ul className="grid gap-3 md:grid-cols-2">
          {list.map((t) => (
            <TeamCard
              key={t.id}
              orgId={orgId}
              team={t}
              members={members.data ?? []}
              canManage={canManage}
            />
          ))}
        </ul>
      </QueryState>
    </section>
  );
}
