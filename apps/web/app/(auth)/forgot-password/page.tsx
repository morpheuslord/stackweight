import type { Metadata } from "next";
import { ForgotPasswordForm } from "@/components/auth/ForgotPasswordForm";

export const metadata: Metadata = { title: "Reset your password" };

export default function ForgotPasswordPage() {
  return (
    <div className="w-full">
      <p className="eyebrow">password reset</p>
      <h1 className="mt-1.5 text-h1 font-semibold [font-stretch:85%]">Forgot your password?</h1>
      <p className="mt-1.5 mb-6 text-ink-3">
        Enter the email you sign in with and we&rsquo;ll send a link to set a new one.
      </p>
      <ForgotPasswordForm />
    </div>
  );
}
