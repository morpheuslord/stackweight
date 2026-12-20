"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { useSignOut } from "@/lib/api/hooks/auth";
import type { Me } from "@/lib/api/types";

const item =
  "block w-full rounded-control px-2.5 py-1.5 text-left text-caption text-ink hover:bg-surface-3 focus-visible:bg-surface-3";

/** The avatar button and its menu: account, organisation settings and sign out. */
export function UserMenu({ me, org }: { me: Me | undefined; org: string | undefined }) {
  const router = useRouter();
  const signOut = useSignOut();
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent) {
        if (e.key !== "Escape") return;
        setOpen(false);
        button.current?.focus();
        return;
      }
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return (
    <div ref={root} className="relative">
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={me ? `Account menu for ${me.name}` : "Account menu"}
        onClick={() => {
          setOpen((o) => !o);
        }}
        className="grid size-8 place-items-center rounded-full bg-accent-weak text-micro font-semibold text-accent"
      >
        {me?.initials ?? ""}
      </button>
      {open ? (
        <div
          id={menuId}
          className="absolute top-10 right-0 z-40 w-60 rounded-panel border border-line bg-surface p-1.5 shadow-[0_8px_24px_rgb(0_0_0/0.12)]"
        >
          {me ? (
            <p className="border-b border-line px-2.5 pt-1 pb-2 text-caption">
              <span className="block font-medium text-ink">{me.name}</span>
              <span className="block truncate text-ink-3">{me.email}</span>
            </p>
          ) : null}
          <ul className="flex flex-col pt-1.5">
            <li>
              <Link
                href="/account"
                className={item}
                onClick={() => {
                  setOpen(false);
                }}
              >
                Account and two-step sign-in
              </Link>
            </li>
            {org ? (
              <li>
                <Link
                  href={`/${org}/settings`}
                  className={item}
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  Organisation settings
                </Link>
              </li>
            ) : null}
            {me?.is_superadmin ? (
              <li>
                <Link
                  href="/admin"
                  className={item}
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  Instance administration
                </Link>
              </li>
            ) : null}
            <li>
              <button
                type="button"
                className={item}
                disabled={signOut.isPending}
                onClick={() => {
                  signOut.mutate(undefined, {
                    onSettled: () => {
                      router.replace("/sign-in");
                    },
                  });
                }}
              >
                Sign out
              </button>
            </li>
          </ul>
        </div>
      ) : null}
    </div>
  );
}
