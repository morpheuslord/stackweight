import type { Metadata } from "next";
import { SignInForm } from "@/components/auth/SignInForm";
import { MOCK_MODE } from "@/lib/env";
import { MOCK_PASSWORD, MOCK_TOTP } from "@/lib/mocks/projects";
import { ssoErrorMessage } from "@/lib/next-path";

export const metadata: Metadata = { title: "Sign in" };

type Search = Promise<Record<string, string | string[] | undefined>>;

const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

export default async function SignInPage({ searchParams }: { searchParams: Search }) {
  const params = await searchParams;
  return (
    <div className="w-full">
      <p className="flex items-center gap-2 font-mono text-micro tracking-[0.16em] text-ink-3 uppercase">
        <span aria-hidden className="inline-block h-px w-6 bg-primary" />
        Welcome back
      </p>
      <h1 className="type-heading mt-3 text-[2.6rem] leading-none">Sign in</h1>
      <p className="mt-3 mb-8 text-ink-2">
        See what your stack costs and where it gives way first.
      </p>
      <SignInForm next={first(params.next)} ssoError={ssoErrorMessage(first(params.sso_error))} />
      {MOCK_MODE ? (
        <p className="mt-8 rounded-control border border-dashed border-line-strong p-3 text-caption text-ink-3">
          Mock mode: any email with the password <code className="text-ink">{MOCK_PASSWORD}</code>.
          An email that starts with <code className="text-ink">totp@</code> gets the code step; the
          code is <code className="text-ink">{MOCK_TOTP}</code>.
        </p>
      ) : null}
    </div>
  );
}
