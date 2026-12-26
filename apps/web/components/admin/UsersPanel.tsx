"use client";

import { Search } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Input } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import type { InstanceUser } from "@/lib/api/admin-source";
import { useInstanceUsers, useUpdateInstanceUser } from "@/lib/api/hooks/admin";
import { useMe } from "@/lib/api/hooks/auth";
import { displayName, initialsOf } from "@/lib/api/people";
import { cn } from "@/lib/cn";
import { shortDate } from "@/lib/format";

export function matchesUser(u: InstanceUser, q: string): boolean {
  const s = q.trim().toLowerCase();
  if (!s) return true;
  return [u.email, u.display_name ?? "", ...u.orgs].join(" ").toLowerCase().includes(s);
}

function Flag({ on, yes, no }: { on: boolean; yes: string; no: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 text-caption",
        on ? "text-ink" : "text-ink-3",
      )}
    >
      <span
        aria-hidden
        className={cn(
          "inline-block size-2 rounded-full",
          on ? "bg-band-low" : "border border-line-strong",
        )}
      />
      {on ? yes : no}
    </span>
  );
}

/** Whether a change would leave no enabled superadmin; the server refuses it too. */
export function isLastActiveSuperadmin(u: InstanceUser, all: InstanceUser[]): boolean {
  if (!u.is_superadmin || u.disabled) return false;
  return all.filter((x) => x.is_superadmin && !x.disabled).length <= 1;
}

type Pending = "disable" | "revoke" | null;

function UserActions({
  user,
  all,
  self,
}: {
  user: InstanceUser;
  all: InstanceUser[];
  self: boolean;
}) {
  const update = useUpdateInstanceUser();
  const [confirming, setConfirming] = useState<Pending>(null);
  const name = displayName(user);
  const last = isLastActiveSuperadmin(user, all);
  const run = (change: { disabled?: boolean; is_superadmin?: boolean }) => {
    update.mutate(
      { id: user.id, change },
      {
        onSettled: () => {
          setConfirming(null);
        },
      },
    );
  };
  if (confirming) {
    const disabling = confirming === "disable";
    return (
      <div className="flex flex-col items-end gap-1.5">
        <span className="text-caption text-ink-2">
          {disabling ? "Signs them out and blocks sign-in." : "They keep their organisation roles."}
        </span>
        <span className="inline-flex items-center gap-2">
          <Button
            size="sm"
            variant="danger"
            pending={update.isPending}
            onClick={() => {
              run(disabling ? { disabled: true } : { is_superadmin: false });
            }}
          >
            {disabling ? `Disable ${name}` : `Remove admin from ${name}`}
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
      </div>
    );
  }
  const lockedReason = last ? "The last enabled superadmin cannot be disabled or demoted." : null;
  return (
    <div className="flex flex-col items-end gap-1.5">
      <span className="inline-flex items-center gap-2">
        {user.is_superadmin ? (
          <Button
            size="sm"
            aria-label={`Remove instance administration from ${name}`}
            disabled={last || update.isPending}
            title={lockedReason ?? undefined}
            onClick={() => {
              setConfirming("revoke");
            }}
          >
            Remove admin
          </Button>
        ) : (
          <Button
            size="sm"
            aria-label={`Make ${name} a superadmin`}
            pending={update.isPending}
            onClick={() => {
              run({ is_superadmin: true });
            }}
          >
            Make admin
          </Button>
        )}
        {user.disabled ? (
          <Button
            size="sm"
            aria-label={`Enable ${name}`}
            pending={update.isPending}
            onClick={() => {
              run({ disabled: false });
            }}
          >
            Enable
          </Button>
        ) : (
          <Button
            size="sm"
            variant="danger"
            aria-label={`Disable ${name}`}
            disabled={self || last || update.isPending}
            title={self ? "You cannot disable your own account." : (lockedReason ?? undefined)}
            onClick={() => {
              setConfirming("disable");
            }}
          >
            Disable
          </Button>
        )}
      </span>
      <ErrorNote error={update.error} />
    </div>
  );
}

/** Every account on this instance: disable or enable it, grant or revoke instance admin. */
export function UsersPanel() {
  const users = useInstanceUsers();
  const me = useMe();
  const [q, setQ] = useState("");
  const list = (users.data ?? []).filter((u) => matchesUser(u, q));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-sm">
          <Search
            aria-hidden
            size={14}
            className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-ink-3"
          />
          <label htmlFor="user-search" className="sr-only">
            Search users
          </label>
          <Input
            id="user-search"
            type="search"
            placeholder="Search by email, name or organisation"
            className="pl-8"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
            }}
          />
        </div>
        {users.data ? (
          <p className="text-caption text-ink-3">
            {users.data.length} accounts, {users.data.filter((u) => u.is_superadmin).length} with
            instance administration
          </p>
        ) : null}
      </div>
      <QueryState
        query={users}
        what="users"
        empty={users.data && list.length === 0 ? "No users match this search." : null}
      >
        <div className="relative overflow-x-auto rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[880px] text-left">
            <caption className="sr-only">Users on this instance</caption>
            <thead>
              <tr className="border-b border-line text-micro text-ink-3">
                <th scope="col" className="px-4 py-2.5 font-medium">
                  Person
                </th>
                <th scope="col" className="px-3 py-2.5 font-medium">
                  Organisations
                </th>
                <th scope="col" className="px-3 py-2.5 font-medium">
                  Two-step sign-in
                </th>
                <th scope="col" className="px-3 py-2.5 font-medium">
                  Instance role
                </th>
                <th scope="col" className="px-3 py-2.5 font-medium">
                  Joined
                </th>
                <th scope="col" className="px-4 py-2.5 text-right font-medium">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((u) => (
                <tr
                  key={u.id}
                  className={cn(
                    "border-t border-line first:border-t-0",
                    u.disabled && "bg-surface-2",
                  )}
                >
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-3">
                      <span
                        aria-hidden
                        className="grid size-8 shrink-0 place-items-center rounded-full bg-surface-3 text-micro font-semibold text-ink"
                      >
                        {initialsOf(displayName(u))}
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-ink">
                          {displayName(u)}
                          {u.disabled ? (
                            <span className="ml-2 text-caption font-normal text-ink-3">
                              disabled
                            </span>
                          ) : null}
                        </span>
                        <span className="block truncate text-caption text-ink-3">{u.email}</span>
                      </span>
                    </div>
                  </td>
                  <td className="px-3 py-3 text-caption text-ink-2">
                    {u.orgs.join(", ") || "none"}
                  </td>
                  <td className="px-3 py-3">
                    <Flag on={u.totp_enabled} yes="On" no="Off" />
                  </td>
                  <td className="px-3 py-3 text-caption text-ink-2">
                    {u.is_superadmin ? "Superadmin" : "Member"}
                  </td>
                  <td className="px-3 py-3 text-caption text-ink-3">{shortDate(u.created_at)}</td>
                  <td className="px-4 py-3 text-right">
                    <UserActions user={u} all={users.data ?? []} self={me.data?.id === u.id} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </QueryState>
    </div>
  );
}
