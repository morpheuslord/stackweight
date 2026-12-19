"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/errors";
import { useVerifyTotp } from "@/lib/api/hooks/auth";
import { AFTER_SIGN_IN, TOTP_CHALLENGE_KEY } from "./SignInForm";

export function TotpForm() {
  const router = useRouter();
  const verify = useVerifyTotp();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | undefined>();

  const onSubmit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    const challenge = sessionStorage.getItem(TOTP_CHALLENGE_KEY);
    if (!challenge) {
      setError("Your sign-in expired. Go back and enter your email and password again.");
      return;
    }
    if (!/^\d{6}$/.test(code)) {
      setError("Enter the six digits from your authenticator app.");
      return;
    }
    verify.mutate(
      { challenge, code },
      {
        onSuccess: () => {
          sessionStorage.removeItem(TOTP_CHALLENGE_KEY);
          router.push(AFTER_SIGN_IN);
        },
        onError: (err) => {
          setError(err instanceof ApiError ? err.message : "The server did not answer. Try again.");
        },
      },
    );
  };

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <Field
        label="Six-digit code"
        hint="From the authenticator app you set up for Stackweight."
        error={error}
      >
        {({ id, describedBy, invalid }) => (
          <Input
            id={id}
            value={code}
            onChange={(e) => {
              setCode(e.target.value.replace(/\D/g, "").slice(0, 6));
              setError(undefined);
            }}
            inputMode="numeric"
            autoComplete="one-time-code"
            autoFocus
            aria-describedby={describedBy}
            aria-invalid={invalid}
            className="type-figure h-12 text-center text-h1 tracking-[0.4em]"
          />
        )}
      </Field>
      <Button type="submit" variant="primary" pending={verify.isPending} className="w-full">
        Verify code
      </Button>
    </form>
  );
}
