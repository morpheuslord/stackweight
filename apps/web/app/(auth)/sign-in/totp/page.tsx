import type { Metadata } from "next";
import Link from "next/link";
import { TotpForm } from "@/components/auth/TotpForm";

export const metadata: Metadata = { title: "Enter your code" };

export default function TotpPage() {
  return (
    <div className="w-full">
      <p className="eyebrow">step 2 of 2</p>
      <h1 className="mt-1.5 text-h1 font-semibold [font-stretch:85%]">Enter your code</h1>
      <p className="mt-1.5 mb-6 text-ink-3">Your account has two-step sign-in turned on.</p>
      <TotpForm />
      <hr className="mt-[22px] mb-3.5 border-line" />
      <Link href="/sign-in" className="link text-caption">
        Use a different account
      </Link>
    </div>
  );
}
