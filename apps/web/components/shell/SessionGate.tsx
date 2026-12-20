"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { ApiError } from "@/lib/api/errors";
import { useMe } from "@/lib/api/hooks/auth";

/**
 * Keeps signed-in screens for signed-in people. Without a session it goes to sign-in and
 * comes back afterwards; a session that may only enrol a second factor goes to the account
 * page. The server still checks every request.
 */
export function SessionGate() {
  const me = useMe();
  const router = useRouter();
  const pathname = usePathname();
  const signedOut = me.error instanceof ApiError && me.error.status === 401;
  const mustEnrol = me.data?.mfa_enrolment_required === true && pathname !== "/account";

  useEffect(() => {
    if (signedOut) router.replace(`/sign-in?next=${encodeURIComponent(pathname)}`);
    else if (mustEnrol) router.replace("/account?enrol=1");
  }, [mustEnrol, pathname, router, signedOut]);
  return null;
}
