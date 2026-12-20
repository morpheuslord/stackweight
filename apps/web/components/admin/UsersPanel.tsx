"use client";

import { Search } from "lucide-react";
import { useState } from "react";
import { Input } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import type { InstanceUser } from "@/lib/api/admin-source";
import { useInstanceUsers } from "@/lib/api/hooks/admin";
import { displayName, initialsOf } from "@/lib/api/people";
import { cn } from "@/lib/cn";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";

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

/** Every account on this instance, read only until the server serves user management. */
export function UsersPanel() {
  const users = useInstanceUsers();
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
        <div className="overflow-x-auto rounded-panel border border-line bg-surface">
          <table className="w-full min-w-[720px] text-left">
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
                  Last seen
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
                        className="grid size-8 shrink-0 place-items-center rounded-full bg-accent-weak text-micro font-semibold text-accent"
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
                  <td className="px-3 py-3 text-caption text-ink-3">
                    {u.last_seen_at ? ago(u.last_seen_at, now()) : "never"}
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
