"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { KeyRound } from "lucide-react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/errors";
import { BAD_CREDENTIALS, useAuthConfig, useSignIn } from "@/lib/api/hooks/auth";
import { needsSecondFactor, type Session } from "@/lib/api/types";
import { MOCK_MODE } from "@/lib/env";
import { NEXT_KEY, safeNext, TOTP_TOKEN_KEY } from "@/lib/next-path";

/** Where a new session goes: account security first when an organisation requires TOTP. */
export function afterSession(session: Session, next: string): string {
  return session.mfa_enrolment_required ? "/account?enrol=1" : next;
}

const schema = z.object({
  email: z.email({ error: "Enter an email address, for example name@company.com." }),
  password: z.string().min(1, { error: "Enter your password." }),
});
type Values = z.infer<typeof schema>;

interface SignInFormProps {
  /** Same-site path to open after signing in. */
  next?: string | null;
  /** Message for a failed single sign-on, from the callback's `sso_error`. */
  ssoError?: string | null;
}

export function SignInForm({ next, ssoError }: SignInFormProps) {
  const router = useRouter();
  const config = useAuthConfig();
  const signIn = useSignIn();
  const target = safeNext(next);
  const { register, handleSubmit, setError, formState } = useForm<Values>({
    resolver: zodResolver(schema),
  });

  const onSubmit = handleSubmit((values) => {
    signIn.mutate(values, {
      onSuccess: (result) => {
        if (needsSecondFactor(result)) {
          sessionStorage.setItem(TOTP_TOKEN_KEY, result.mfa_token);
          sessionStorage.setItem(NEXT_KEY, target);
          router.push("/sign-in/totp");
        } else {
          router.push(afterSession(result, target));
        }
      },
      onError: (error) => {
        const message =
          error instanceof ApiError && error.status === 401
            ? BAD_CREDENTIALS
            : error instanceof ApiError && error.status === 429
              ? (error.problem.detail ?? "Too many attempts. Wait and try again.")
              : "The server did not answer. Check your connection and try again.";
        setError("password", { message });
      },
    });
  });

  const oidc = config.data?.oidc;
  return (
    <div className="flex flex-col gap-6">
      {ssoError ? (
        <p
          role="alert"
          className="rounded-control border border-band-high bg-band-high-weak px-3 py-2.5 text-caption text-ink"
        >
          {ssoError}
        </p>
      ) : null}
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
        <Field label="Email" error={formState.errors.email?.message}>
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              type="email"
              autoComplete="username"
              autoFocus
              aria-describedby={describedBy}
              aria-invalid={invalid}
              {...register("email")}
            />
          )}
        </Field>
        <Field label="Password" error={formState.errors.password?.message}>
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              type="password"
              autoComplete="current-password"
              aria-describedby={describedBy}
              aria-invalid={invalid}
              {...register("password")}
            />
          )}
        </Field>
        <Button type="submit" variant="primary" pending={signIn.isPending} className="mt-1 w-full">
          Sign in
        </Button>
      </form>
      {oidc?.enabled ? (
        <>
          <div className="flex items-center gap-3 text-caption text-ink-3" aria-hidden>
            <span className="h-px flex-1 bg-line" />
            or
            <span className="h-px flex-1 bg-line" />
          </div>
          <a
            href={MOCK_MODE ? target : "/api/v1/auth/oidc/login"}
            className="inline-flex h-9 items-center justify-center gap-2 rounded-control border border-line-strong bg-surface font-medium hover:bg-surface-2"
          >
            <KeyRound aria-hidden size={15} />
            Sign in with {oidc.label}
          </a>
        </>
      ) : null}
    </div>
  );
}
