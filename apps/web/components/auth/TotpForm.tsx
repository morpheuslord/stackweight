"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/errors";
import { useVerifyTotp } from "@/lib/api/hooks/auth";
import { clearPendingSignIn, pendingSignIn } from "@/lib/auth/pending-sign-in";
import { safeNext } from "@/lib/next-path";
import { afterSession } from "./SignInForm";

const EXPIRED = "Your sign-in expired. Go back and enter your email and password again.";

/**
 * The second sign-in step. After a password sign-in the challenge is in session storage;
 * after single sign-on the server keeps it in its own cookie, so none is sent.
 */
export function TotpForm() {
  const router = useRouter();
  const verify = useVerifyTotp();
  const [recovery, setRecovery] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | undefined>();
  // After single sign-on there is no pending challenge; the SSO link carried the choice.
  const [remember, setRemember] = useState(false);
  const fromPassword = pendingSignIn() !== null;

  const onSubmit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    const value = code.trim();
    if (!recovery && !/^\d{6}$/.test(value)) {
      setError("Enter the six digits from your authenticator app.");
      return;
    }
    if (recovery && value.length < 6) {
      setError("Enter one of the recovery codes you saved when you set up the app.");
      return;
    }
    const challenge = pendingSignIn();
    const token = challenge?.mfaToken ?? null;
    verify.mutate(
      { mfaToken: token, code: value, remember: challenge?.remember ?? remember },
      {
        onSuccess: (session) => {
          const next = safeNext(challenge?.next ?? null);
          clearPendingSignIn();
          router.push(afterSession(session, next));
        },
        onError: (err) => {
          if (err instanceof ApiError && err.status === 401) {
            setError(
              token || recovery
                ? recovery
                  ? "That recovery code did not match or was already used."
                  : "That code did not match. Enter the current code from your authenticator app."
                : EXPIRED,
            );
          } else {
            setError(
              err instanceof ApiError ? err.message : "The server did not answer. Try again.",
            );
          }
        },
      },
    );
  };

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field
        label={recovery ? "Recovery code" : "Six-digit code"}
        hint={
          recovery
            ? "Each recovery code works once."
            : "From the authenticator app you set up for Stackweight."
        }
        error={error}
      >
        {({ id, describedBy, invalid }) => (
          <Input
            id={id}
            value={code}
            onChange={(e) => {
              setCode(
                recovery
                  ? e.target.value.slice(0, 64)
                  : e.target.value.replace(/\D/g, "").slice(0, 6),
              );
              setError(undefined);
            }}
            inputMode={recovery ? "text" : "numeric"}
            autoComplete="one-time-code"
            autoFocus
            spellCheck={false}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            className={
              recovery
                ? "type-figure h-12 text-center text-lead tracking-[0.12em]"
                : "type-figure h-12 text-center text-h2 tracking-[0.4em]"
            }
          />
        )}
      </Field>
      {fromPassword ? null : (
        <label className="flex items-center gap-2 text-control text-ink-2">
          <input
            type="checkbox"
            className="checkbox"
            checked={remember}
            onChange={(e) => {
              setRemember(e.target.checked);
            }}
          />
          Keep me signed in on this device
        </label>
      )}
      <Button
        type="submit"
        variant="primary"
        size="lg"
        pending={verify.isPending}
        className="w-full"
      >
        Verify code
      </Button>
      <button
        type="button"
        className="link self-start text-caption font-medium"
        onClick={() => {
          setRecovery((r) => !r);
          setCode("");
          setError(undefined);
        }}
      >
        {recovery ? "Use a code from the app instead" : "Use a recovery code instead"}
      </button>
    </form>
  );
}
