"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowRight, Lock } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/Button";
import { Checkbox, Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { ApiError } from "@/lib/api/errors";
import { BAD_CREDENTIALS, useAuthConfig, useSignIn } from "@/lib/api/hooks/auth";
import { needsSecondFactor, type Session } from "@/lib/api/types";
import { MOCK_MODE } from "@/lib/env";
import { setPendingSignIn } from "@/lib/auth/pending-sign-in";
import { safeNext } from "@/lib/next-path";

/** Where a new session goes: account security first when an organisation requires TOTP. */
export function afterSession(session: Session, next: string): string {
  return session.mfa_enrolment_required ? "/account?enrol=1" : next;
}

const schema = z.object({
  email: z.email({ error: "Enter an email address, for example name@company.com." }),
  password: z.string().min(1, { error: "Enter your password." }),
  remember: z.boolean(),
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
  const { register, handleSubmit, setError, formState, control } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "", remember: false },
  });
  const remember = useWatch({ control, name: "remember" });

  const onSubmit = handleSubmit((values) => {
    signIn.mutate(values, {
      onSuccess: (result) => {
        if (needsSecondFactor(result)) {
          setPendingSignIn(result.mfa_token, target, values.remember);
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

  const c = config.data;
  const oidc = c?.oidc;
  const ssoHref = MOCK_MODE ? target : `/api/v1/auth/oidc/login${remember ? "?remember=true" : ""}`;
  return (
    <div className="flex flex-col">
      {ssoError ? (
        <Note tone="err" role="alert" className="mb-5">
          {ssoError}
        </Note>
      ) : null}
      {oidc?.enabled ? (
        <>
          <a href={ssoHref} className="btn lg wide no-underline">
            <Lock aria-hidden size={15} strokeWidth={1.75} />
            Continue with {oidc.label}
          </a>
          <div
            className="my-5 flex items-center gap-3 text-caption text-ink-3 before:h-px before:flex-1 before:bg-line after:h-px after:flex-1 after:bg-line"
            aria-hidden
          >
            or with email
          </div>
        </>
      ) : null}
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3.5">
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
        <Field
          label="Password"
          error={formState.errors.password?.message}
          aside={
            c?.password_reset ? (
              <Link href="/forgot-password" className="link text-[12.5px] font-normal text-ink-3">
                Forgot it?
              </Link>
            ) : c ? (
              <span className="text-[12.5px] font-normal text-ink-3">Ask an admin to reset it</span>
            ) : null
          }
        >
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
        <label className="flex items-center gap-2 text-control text-ink-2">
          <Checkbox aria-describedby="remember-hint" {...register("remember")} />
          Keep me signed in on this device
        </label>
        <p id="remember-hint" className="sr-only">
          {c
            ? `Stays signed in for ${String(c.remember_days)} days, even after the browser closes.`
            : "Stays signed in after the browser closes."}
        </p>
        {remember && c ? (
          <p className="-mt-1.5 pl-6 text-caption text-ink-3" aria-hidden>
            For {c.remember_days} days. Leave it off on a shared computer.
          </p>
        ) : null}
        <Button
          type="submit"
          variant="primary"
          size="lg"
          pending={signIn.isPending}
          className="group mt-1 w-full"
        >
          Sign in
          <ArrowRight
            aria-hidden
            size={15}
            className="transition-transform duration-[var(--dur-quick)] group-hover:translate-x-0.5"
          />
        </Button>
      </form>
      <hr className="mt-[22px] mb-3.5 border-line" />
      <p className="text-caption text-ink-3">
        No account? Ask an organisation owner for an invite link.
      </p>
    </div>
  );
}
