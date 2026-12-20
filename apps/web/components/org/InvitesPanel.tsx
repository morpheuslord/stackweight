"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CopyButton } from "@/components/ui/CopyButton";
import { Field, Input, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { useCreateInvite, useInvites, useWithdrawInvite } from "@/lib/api/hooks/org";
import type { InviteCreated, OrgRole } from "@/lib/api/types";
import { shortDate } from "@/lib/format";
import { assignableRoles, ErrorNote, ROLE_LABEL, td, th } from "./shared";

/** What happened to a new invitation: emailed, or a link to pass on by hand. */
export function InviteNotice({ created }: { created: InviteCreated }) {
  const { invite } = created;
  return (
    <div role="status" className="rounded-panel border-2 border-band-low bg-band-low-weak p-4">
      <p className="font-semibold text-ink">
        {created.emailed
          ? `Invitation emailed to ${invite.email}`
          : `Invitation for ${invite.email}`}
      </p>
      {created.link ? (
        <>
          <p className="mt-1 text-caption text-ink-2">
            Send this link to them. It works once, and Stackweight does not show it again.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <code
              data-testid="invite-link"
              className="min-w-0 flex-1 truncate rounded-control border border-line bg-surface px-3 py-2 text-caption text-ink"
            >
              {created.link}
            </code>
            <CopyButton text={created.link} label="Copy link" size="sm" />
          </div>
        </>
      ) : null}
      <p className="mt-2 text-caption text-ink-2">
        Expires {shortDate(invite.expires_at)}. They join as {ROLE_LABEL[invite.role].toLowerCase()}
        .
      </p>
    </div>
  );
}

/** Invite people by email and withdraw invitations nobody has used yet. */
export function InvitesPanel({
  orgId,
  canInviteOwners,
}: {
  orgId: string;
  canInviteOwners: boolean;
}) {
  const invites = useInvites(orgId);
  const create = useCreateInvite(orgId);
  const withdraw = useWithdrawInvite(orgId);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<OrgRole>("member");
  const [error, setError] = useState<string | undefined>();
  const list = invites.data ?? [];

  return (
    <section aria-labelledby="invites-heading" className="flex flex-col gap-4">
      <h2 id="invites-heading" className="type-heading text-h1">
        Invitations
      </h2>
      <form
        noValidate
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const value = email.trim();
          if (!/^[^\s@]+@[^\s@]+$/.test(value)) {
            setError("Enter an email address, for example name@company.com.");
            return;
          }
          create.mutate(
            { email: value, role },
            {
              onSuccess: () => {
                setEmail("");
              },
            },
          );
        }}
      >
        <Field label="Email" error={error} className="min-w-[260px] flex-1">
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              type="email"
              value={email}
              placeholder="name@company.com"
              aria-describedby={describedBy}
              aria-invalid={invalid}
              onChange={(e) => {
                setEmail(e.target.value);
                setError(undefined);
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
              {assignableRoles(canInviteOwners).map((r) => (
                <option key={r} value={r}>
                  {ROLE_LABEL[r]}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Button type="submit" variant="primary" pending={create.isPending}>
          Send invitation
        </Button>
      </form>
      <ErrorNote error={create.error ?? withdraw.error} />
      {create.data ? <InviteNotice created={create.data} /> : null}
      <QueryState
        query={invites}
        what="invitations"
        empty={
          list.length === 0
            ? "No pending invitations. An invitation link stays valid until it expires or is withdrawn."
            : null
        }
      >
        <div className="overflow-x-auto rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[560px] text-body">
            <caption className="sr-only">Pending invitations</caption>
            <thead>
              <tr className="border-b border-line text-left text-caption text-ink-3">
                <th scope="col" className={th}>
                  Email
                </th>
                <th scope="col" className={th}>
                  Role
                </th>
                <th scope="col" className={th}>
                  Expires
                </th>
                <th scope="col" className={th}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((i) => (
                <tr key={i.id} className="border-b border-line last:border-b-0">
                  <th scope="row" className={`${td} text-left font-medium`}>
                    {i.email}
                    <span className="block text-caption font-normal text-ink-3">
                      Sent {shortDate(i.created_at)}
                    </span>
                  </th>
                  <td className={`${td} text-ink-2`}>{ROLE_LABEL[i.role]}</td>
                  <td className={`${td} text-caption text-ink-2`}>{shortDate(i.expires_at)}</td>
                  <td className={`${td} text-right`}>
                    <Button
                      size="sm"
                      variant="danger"
                      aria-label={`Withdraw the invitation for ${i.email}`}
                      onClick={() => {
                        withdraw.mutate(i.id);
                      }}
                    >
                      Withdraw
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </QueryState>
    </section>
  );
}
