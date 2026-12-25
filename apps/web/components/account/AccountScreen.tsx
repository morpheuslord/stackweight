"use client";

import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/Button";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { useMe, useSignOut } from "@/lib/api/hooks/auth";
import { PasswordForm } from "./PasswordForm";
import { Terminals } from "./Terminals";
import { TotpSection } from "./TotpSection";

/** The signed-in person's own settings: password, two-step sign-in and signing out. */
export function AccountScreen({ enrol }: { enrol: boolean }) {
  const router = useRouter();
  const me = useMe();
  const signOut = useSignOut();
  const user = me.data;
  const mustEnrol = enrol || (user?.mfa_enrolment_required ?? false);
  return (
    <main id="main" className="page max-w-[860px]">
      <QueryState query={me} what="your account">
        {user ? (
          <div className="flex flex-col gap-6">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="eyebrow">you</p>
                <h1 className="page-title mt-1.5">Account</h1>
                <p className="lede mt-1.5">
                  {user.name} <span className="font-mono text-[12.5px]">{user.email}</span>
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
              <p role="alert" className="note warn">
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
            {user.mfa_enrolment_required ? null : (
              <Panel
                title="Connected terminals"
                description="Machines where somebody signed in as you with stackweight login."
              >
                <Terminals />
              </Panel>
            )}
          </div>
        ) : null}
      </QueryState>
    </main>
  );
}
