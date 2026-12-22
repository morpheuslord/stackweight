import type { Metadata } from "next";
import { ResetPasswordForm } from "@/components/auth/ResetPasswordForm";

export const metadata: Metadata = {
  title: "Set a new password",
  // The address carries a single-use token: keep it out of search engines and referrers.
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

type Search = Promise<Record<string, string | string[] | undefined>>;

export default async function ResetPasswordPage({ searchParams }: { searchParams: Search }) {
  const raw = (await searchParams).token;
  const token = (Array.isArray(raw) ? raw[0] : raw)?.trim() || null;
  return (
    <div className="w-full">
      <p className="eyebrow">password reset</p>
      <h1 className="mt-1.5 text-h1 font-semibold [font-stretch:85%]">Set a new password</h1>
      <p className="mt-1.5 mb-6 text-ink-3">Choose a password you don&rsquo;t use anywhere else.</p>
      <ResetPasswordForm token={token} />
    </div>
  );
}
