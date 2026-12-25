"use client";

import { LogOut, Settings, ShieldCheck, User } from "lucide-react";
import { useRouter } from "next/navigation";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/Menu";
import { useSignOut } from "@/lib/api/hooks/auth";
import type { Me } from "@/lib/api/types";

/** The avatar button and its menu: account, organisation settings and sign out. */
export function UserMenu({ me, org }: { me: Me | undefined; org: string | undefined }) {
  const router = useRouter();
  const signOut = useSignOut();
  return (
    <Menu>
      <MenuTrigger
        aria-label={me ? `Account menu for ${me.name}` : "Account menu"}
        // Drawn by CSS: the initials are a picture of the name, not text the label has to repeat.
        className="avatar cursor-pointer before:content-[attr(data-initials)]"
        data-initials={me?.initials ?? ""}
      />
      <MenuContent align="end" className="w-64">
        {me ? (
          <div className="border-b border-line px-2.5 pt-1.5 pb-2.5 text-caption">
            <span className="block font-medium text-ink">{me.name}</span>
            <span className="block truncate text-ink-3">{me.email}</span>
          </div>
        ) : null}
        <div className="pt-1">
          <MenuItem
            onSelect={() => {
              router.push("/account");
            }}
          >
            <User aria-hidden size={14} /> Account and two-step sign-in
          </MenuItem>
          {org ? (
            <MenuItem
              onSelect={() => {
                router.push(`/${org}/settings`);
              }}
            >
              <Settings aria-hidden size={14} /> Organisation settings
            </MenuItem>
          ) : null}
          {me?.is_superadmin ? (
            <MenuItem
              onSelect={() => {
                router.push("/admin");
              }}
            >
              <ShieldCheck aria-hidden size={14} /> Instance administration
            </MenuItem>
          ) : null}
          <MenuSeparator />
          <MenuItem
            disabled={signOut.isPending}
            onSelect={() => {
              signOut.mutate(undefined, {
                onSettled: () => {
                  router.replace("/sign-in");
                },
              });
            }}
          >
            <LogOut aria-hidden size={14} /> Sign out
          </MenuItem>
        </div>
      </MenuContent>
    </Menu>
  );
}
