import type { Metadata } from "next";
import { SignInForm } from "@/components/auth/SignInForm";
import { MOCK_MODE } from "@/lib/env";
import { MOCK_PASSWORD, MOCK_TOTP } from "@/lib/mocks/projects";

export const metadata: Metadata = { title: "Sign in" };

export default function SignInPage() {
  return (
    <div className="mx-auto w-full max-w-[360px]">
      <h1 className="type-heading text-display leading-none">Sign in</h1>
      <p className="mt-3 mb-8 text-ink-2">
        See what your stack costs and where it gives way first.
      </p>
      <SignInForm />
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
