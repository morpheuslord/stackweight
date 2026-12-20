"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { displayName } from "@/lib/api/people";
import { useMe } from "@/lib/api/hooks/auth";
import {
  useAddMember,
  useChangeMemberRole,
  useMembers,
  useRemoveMember,
} from "@/lib/api/hooks/org";
import type { OrgRole } from "@/lib/api/types";
import { shortDate } from "@/lib/format";
import { assignableRoles, ErrorNote, ROLE_LABEL, td, th } from "./shared";

interface MembersPanelProps {
  orgId: string;
  canManage: boolean;
  canManageOwners: boolean;
}

/** Everyone in the organisation. Owners and admins change roles, add and remove people. */
export function MembersPanel({ orgId, canManage, canManageOwners }: MembersPanelProps) {
  const members = useMembers(orgId);
  const me = useMe();
  const add = useAddMember(orgId);
  const change = useChangeMemberRole(orgId);
  const remove = useRemoveMember(orgId);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<OrgRole>("member");
  const [confirming, setConfirming] = useState<string | null>(null);
  const roles = assignableRoles(canManageOwners);
  const list = members.data ?? [];

  return (
    <section aria-labelledby="members-heading" className="flex flex-col gap-4">
      <h2 id="members-heading" className="type-heading text-h1">
        Members
      </h2>
      {canManage ? (
        <form
          noValidate
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!email.includes("@")) return;
            add.mutate(
              { email: email.trim(), role },
              {
                onSuccess: () => {
                  setEmail("");
                },
              },
            );
          }}
        >
          <Field
            label="Add someone who has an account"
            hint="For anyone else, send an invitation."
            className="min-w-[260px] flex-1"
          >
            {({ id, describedBy }) => (
              <Input
                id={id}
                type="email"
                value={email}
                placeholder="name@company.com"
                aria-describedby={describedBy}
                onChange={(e) => {
                  setEmail(e.target.value);
                  add.reset();
                }}
              />
            )}
          </Field>
          <Field label="Role" className="w-[140px]">
            {({ id }) => (
              <Select
                id={id}
                value={role}
                onChange={(e) => {
                  setRole(e.target.value as OrgRole);
                }}
              >
                {roles.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABEL[r]}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Button
            type="submit"
            variant="primary"
            disabled={!email.includes("@")}
            pending={add.isPending}
          >
            Add member
          </Button>
        </form>
      ) : null}
      <ErrorNote error={add.error ?? change.error ?? remove.error} />
      <QueryState query={members} what="members">
        <div className="overflow-x-auto rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[640px] text-body">
            <caption className="sr-only">Members of the organisation</caption>
            <thead>
              <tr className="border-b border-line text-left text-caption text-ink-3">
                <th scope="col" className={th}>
                  Person
                </th>
                <th scope="col" className={th}>
                  Role
                </th>
                <th scope="col" className={th}>
                  Joined
                </th>
                <th scope="col" className={th}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((m) => {
                const name = displayName(m);
                const self = me.data?.id === m.user_id;
                const editable = canManage && (m.role !== "owner" || canManageOwners);
                return (
                  <tr key={m.user_id} className="border-b border-line last:border-b-0">
                    <th scope="row" className={`${td} text-left font-medium`}>
                      {name}
                      {self ? <span className="font-normal text-ink-3"> (you)</span> : null}
                      <span className="block text-caption font-normal text-ink-3">{m.email}</span>
                    </th>
                    <td className={td}>
                      {editable ? (
                        <Select
                          aria-label={`Role for ${name}`}
                          value={m.role}
                          className="h-8 w-[130px] text-caption"
                          onChange={(e) => {
                            change.mutate({ userId: m.user_id, role: e.target.value as OrgRole });
                          }}
                        >
                          {(m.role === "owner" ? (["owner", ...roles] as OrgRole[]) : roles)
                            .filter((r, i, all) => all.indexOf(r) === i)
                            .map((r) => (
                              <option key={r} value={r}>
                                {ROLE_LABEL[r]}
                              </option>
                            ))}
                        </Select>
                      ) : (
                        <span className="text-ink-2">{ROLE_LABEL[m.role]}</span>
                      )}
                    </td>
                    <td className={`${td} text-caption text-ink-2`}>{shortDate(m.joined_at)}</td>
                    <td className={`${td} text-right`}>
                      {editable ? (
                        confirming === m.user_id ? (
                          <span className="inline-flex items-center gap-2">
                            <span className="text-caption text-ink-2">
                              Also removes their teams and grants.
                            </span>
                            <Button
                              size="sm"
                              variant="danger"
                              pending={remove.isPending}
                              onClick={() => {
                                remove.mutate(m.user_id, {
                                  onSettled: () => {
                                    setConfirming(null);
                                  },
                                });
                              }}
                            >
                              Remove {name}
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setConfirming(null);
                              }}
                            >
                              Keep
                            </Button>
                          </span>
                        ) : (
                          <Button
                            size="sm"
                            variant="danger"
                            aria-label={`Remove ${name}`}
                            onClick={() => {
                              setConfirming(m.user_id);
                            }}
                          >
                            Remove
                          </Button>
                        )
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </QueryState>
    </section>
  );
}
