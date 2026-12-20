"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useMe } from "@/lib/api/hooks/auth";
import { CreateOrgForm } from "./CreateOrgForm";

export function Landing() {
  const router = useRouter();
  const me = useMe();
  const unauthorised = me.error instanceof ApiError && me.error.status === 401;
  const target = me.data
    ? me.data.mfa_enrolment_required
      ? "/account?enrol=1"
      : me.data.orgs[0]
        ? `/${me.data.orgs[0].slug}/projects`
        : null
    : null;

  useEffect(() => {
    if (unauthorised) router.replace("/sign-in");
    else if (target) router.replace(target);
  }, [router, target, unauthorised]);

  if (me.isError && !unauthorised) {
    return (
      <div role="alert" className="mx-auto w-full max-w-[360px]">
        <h1 className="type-heading text-display leading-none">Stackweight</h1>
        <p className="mt-3 text-ink-2">{errorMessage(me.error)}</p>
      </div>
    );
  }
  if (me.data && !target) {
    return (
      <div className="mx-auto w-full max-w-[360px]">
        <h1 className="type-heading text-display leading-none">Create an organisation</h1>
        <p className="mt-3 mb-8 text-ink-2">
          Projects belong to an organisation. Create one, or ask an admin of an existing one for an
          invitation.
        </p>
        <CreateOrgForm
          onCreated={(slug) => {
            router.push(`/${slug}/projects`);
          }}
        />
      </div>
    );
  }
  return (
    <p role="status" className="mx-auto text-ink-3">
      Opening Stackweight
    </p>
  );
}
