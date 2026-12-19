import type { Metadata } from "next";
import Link from "next/link";
import { TotpForm } from "@/components/auth/TotpForm";

export const metadata: Metadata = { title: "Enter your code" };

export default function TotpPage() {
  return (
    <div className="mx-auto w-full max-w-[360px]">
      <h1 className="type-heading text-display leading-none">Enter your code</h1>
      <p className="mt-3 mb-8 text-ink-2">Your account has two-step sign-in turned on.</p>
      <TotpForm />
      <Link
        href="/sign-in"
        className="mt-6 inline-block text-caption font-medium text-accent underline underline-offset-4"
      >
        Use a different account
      </Link>
    </div>
  );
}
