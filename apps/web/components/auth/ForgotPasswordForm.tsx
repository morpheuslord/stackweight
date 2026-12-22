"use client";

import { MailCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { ApiError } from "@/lib/api/errors";
import { useAuthConfig, useRequestPasswordReset } from "@/lib/api/hooks/auth";

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** The same words for every address, so the page never says whether an account exists. */
export const RESET_SENT =
  "If an account exists for that address, we've sent a link to reset its password. The link works once, for 30 minutes.";

/** Asks the server to mail a reset link. The answer is the same for every address. */
export function ForgotPasswordForm() {
  const config = useAuthConfig();
  const request = useRequestPasswordReset();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [sent, setSent] = useState<string | null>(null);

  if (config.data && !config.data.password_reset) {
    return (
      <Note>
        This server cannot send email, so it cannot reset passwords by link. Ask an administrator:
        they can set a new password for you or give you a reset link.
      </Note>
    );
  }

  if (sent) {
    return (
      <div role="status" className="flex flex-col gap-4">
        <div className="flex items-start gap-3">
          <MailCheck aria-hidden size={18} strokeWidth={1.75} className="mt-0.5 flex-none" />
          <p className="text-ink-2">{RESET_SENT}</p>
        </div>
        <p className="text-caption text-ink-3">
          Sent to <span className="font-medium text-ink">{sent}</span>. Nothing after a few minutes?
          Check spam, or try again.
        </p>
        <Button
          onClick={() => {
            setSent(null);
          }}
        >
          Use another address
        </Button>
      </div>
    );
  }

  return (
    <form
      noValidate
      className="flex flex-col gap-3.5"
      onSubmit={(e) => {
        e.preventDefault();
        const value = email.trim();
        if (!EMAIL.test(value)) {
          setError("Enter an email address, for example name@company.com.");
          return;
        }
        request.mutate(value, {
          onSuccess: () => {
            setSent(value);
          },
          onError: (err) => {
            setError(
              err instanceof ApiError && err.status === 429
                ? (err.problem.detail ?? "Too many requests. Wait a few minutes and try again.")
                : "The server did not answer. Check your connection and try again.",
            );
          },
        });
      }}
    >
      <Field label="Email" error={error}>
        {({ id, describedBy, invalid }) => (
          <Input
            id={id}
            type="email"
            autoComplete="username"
            autoFocus
            value={email}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            onChange={(e) => {
              setEmail(e.target.value);
              setError(undefined);
            }}
          />
        )}
      </Field>
      <Button
        type="submit"
        variant="primary"
        size="lg"
        pending={request.isPending}
        className="mt-1 w-full"
      >
        Send reset link
      </Button>
      <Link href="/sign-in" className="link self-start text-caption">
        Back to sign in
      </Link>
    </form>
  );
}
