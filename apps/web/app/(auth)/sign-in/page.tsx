import type { Metadata } from "next";
import { headers } from "next/headers";
import { SignInForm } from "@/components/auth/SignInForm";
import { MOCK_MODE } from "@/lib/env";
import { MOCK_PASSWORD, MOCK_TOTP } from "@/lib/mocks/projects";
import { ssoErrorMessage } from "@/lib/next-path";

export const metadata: Metadata = { title: "Sign in" };

type Search = Promise<Record<string, string | string[] | undefined>>;

const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function SignInPage({ searchParams }: { searchParams: Search }) {
  const params = await searchParams;
  const host = (await headers()).get("host");
  return (
    <div className="w-full">
      <h1 className="text-h1 font-semibold [font-stretch:85%]">Sign in</h1>
      <p className="mt-1.5 mb-6 text-ink-3">{host ? `to ${host}` : "to Stackweight"}</p>
      <SignInForm next={first(params.next)} ssoError={ssoErrorMessage(first(params.sso_error))} />
      {MOCK_MODE ? (
        <p className="mt-5 rounded-control border border-dashed border-line-strong p-3 text-caption text-ink-3">
          Mock mode: any email with the password <code className="text-ink">{MOCK_PASSWORD}</code>.
          An email that starts with <code className="text-ink">totp@</code> gets the code step; the
          code is <code className="text-ink">{MOCK_TOTP}</code>.
        </p>
      ) : null}
    </div>
  );
}
