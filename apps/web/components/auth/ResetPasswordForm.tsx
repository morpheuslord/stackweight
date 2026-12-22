"use client";

import { CircleCheck } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { ApiError } from "@/lib/api/errors";
import { useCheckPasswordReset, useConfirmPasswordReset } from "@/lib/api/hooks/auth";
import { newPasswordProblem, PASSWORD_MIN } from "@/lib/auth/password";

const INVALID =
  "This reset link is invalid, already used or expired. Links work once, for 30 minutes.";

/**
 * Sets a new password from an emailed link. The token is read once from the address and
 * then removed from it, so it does not stay in history, the address bar or a shared screen.
 */
export function ResetPasswordForm({ token }: { token: string | null }) {
  const check = useCheckPasswordReset(token);
  const confirm = useConfirmPasswordReset();
  const [values, setValues] = useState({ password: "", confirm: "" });
  const [errors, setErrors] = useState<Partial<Record<"password" | "confirm", string>>>({});
  const [done, setDone] = useState(false);

  useEffect(() => {
    if (token && window.location.search) window.history.replaceState(null, "", "/reset-password");
  }, [token]);

  if (!token || check.isError) {
    return (
      <div className="flex flex-col gap-4">
        <Note tone="err" role="alert">
          {token ? INVALID : "This page needs the link from your reset email."}
        </Note>
        <Link href="/forgot-password" className="btn primary lg wide no-underline">
          Send a new link
        </Link>
        <Link href="/sign-in" className="link self-start text-caption">
          Back to sign in
        </Link>
      </div>
    );
  }

  if (done) {
    return (
      <div role="status" className="flex flex-col gap-4">
        <div className="flex items-start gap-3">
          <CircleCheck
            aria-hidden
            size={18}
            strokeWidth={1.75}
            className="mt-0.5 flex-none text-band-low"
          />
          <p className="text-ink-2">
            Your password is changed. Every session of your account was signed out, on every device,
            so sign in again with the new password.
          </p>
        </div>
        <Link href="/sign-in" className="btn primary lg wide no-underline">
          Sign in
        </Link>
      </div>
    );
  }

  const field = (key: "password" | "confirm", label: string, hint?: string) => (
    <Field label={label} hint={hint} error={errors[key]}>
      {({ id, describedBy, invalid }) => (
        <Input
          id={id}
          type="password"
          autoComplete="new-password"
          autoFocus={key === "password"}
          value={values[key]}
          aria-describedby={describedBy}
          aria-invalid={invalid}
          disabled={check.isPending}
          onChange={(e) => {
            setValues((v) => ({ ...v, [key]: e.target.value }));
            setErrors({});
          }}
        />
      )}
    </Field>
  );

  return (
    <form
      noValidate
      className="flex flex-col gap-3.5"
      onSubmit={(e) => {
        e.preventDefault();
        const problem = newPasswordProblem(values.password, values.confirm);
        if (problem) {
          setErrors({ [problem.field]: problem.message });
          return;
        }
        confirm.mutate(
          { token, password: values.password },
          {
            onSuccess: () => {
              setValues({ password: "", confirm: "" });
              setDone(true);
            },
            onError: (err) => {
              setErrors({
                password:
                  err instanceof ApiError && err.status === 400
                    ? INVALID
                    : err instanceof ApiError
                      ? err.message
                      : "The server did not answer. Try again.",
              });
            },
          },
        );
      }}
    >
      {check.isPending ? (
        <p role="status" className="text-caption text-ink-3">
          Checking the link…
        </p>
      ) : null}
      {field("password", "New password", `${String(PASSWORD_MIN)} characters or more.`)}
      {field("confirm", "Repeat the new password")}
      <Button
        type="submit"
        variant="primary"
        size="lg"
        pending={confirm.isPending}
        disabled={check.isPending || confirm.isPending}
        className="mt-1 w-full"
      >
        Set new password
      </Button>
      <p className="text-caption text-ink-3">
        Setting it signs your account out everywhere, this device included.
      </p>
    </form>
  );
}
