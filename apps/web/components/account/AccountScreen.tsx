"use client";

import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/Button";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { useMe, useSignOut } from "@/lib/api/hooks/auth";
import { PasswordForm } from "./PasswordForm";
import { TotpSection } from "./TotpSection";

/** The signed-in person's own settings: password, two-step sign-in and signing out. */
export function AccountScreen({ enrol }: { enrol: boolean }) {
  const router = useRouter();
  const me = useMe();
  const signOut = useSignOut();
  const user = me.data;
  const mustEnrol = enrol || (user?.mfa_enrolment_required ?? false);
  return (
    <main id="main" className="mx-auto w-full max-w-[860px] px-6 py-8">
      <QueryState query={me} what="your account">
        {user ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <h1 className="type-heading text-display leading-none">Account</h1>
                <p className="mt-2 text-ink-2">
                  {user.name} <span className="text-ink-3">{user.email}</span>
                </p>
              </div>
              <Button
                pending={signOut.isPending}
                onClick={() => {
                  signOut.mutate(undefined, {
                    onSettled: () => {
                      router.replace("/sign-in");
                    },
                  });
                }}
              >
                Sign out
              </Button>
            </div>
            {mustEnrol && !user.totp_enabled ? (
              <p
                role="alert"
                className="rounded-control border border-band-mid bg-band-mid-weak px-3 py-2.5 text-ink"
              >
                An organisation you belong to requires two-step sign-in. Set up an authenticator app
                below to continue.
              </p>
            ) : null}
            <Panel
              title="Two-step sign-in"
              description="A time-based code from an app such as Aegis, 2FAS or 1Password."
            >
              <TotpSection
                enabled={user.totp_enabled}
                onEnrolled={() => {
                  if (mustEnrol) router.replace("/");
                }}
              />
            </Panel>
            {user.mfa_enrolment_required ? null : (
              <Panel title="Password" description="Changing it signs you out everywhere else.">
                <PasswordForm />
              </Panel>
            )}
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
