"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useAcceptInvite, useMe, useSignOut } from "@/lib/api/hooks/auth";
import { api } from "@/lib/api/source";

const MIN_PASSWORD = 12;

function problemText(error: unknown): { text: string; signIn: boolean } {
  if (error instanceof ApiError) {
    if (error.status === 404) {
      return {
        text: "This invitation does not exist, was already used or has expired. Ask the person who invited you for a new link.",
        signIn: false,
      };
    }
    if (error.code === "sign_in_to_accept") return { text: error.message, signIn: true };
  }
  return { text: errorMessage(error), signIn: false };
}

/** Accepts an invitation: at once when signed in, or by creating an account. */
export function InviteAccept({ token }: { token: string }) {
  const router = useRouter();
  const me = useMe();
  const accept = useAcceptInvite(token);
  const signOut = useSignOut();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [fieldError, setFieldError] = useState<string | undefined>();
  const here = `/invite/${encodeURIComponent(token)}`;
  const signInHref = `/sign-in?next=${encodeURIComponent(here)}`;

  const joined = async (orgId: string) => {
    const org = (await api.orgs()).find((o) => o.id === orgId);
    router.push(org ? `/${org.slug}/projects` : "/");
  };
  const onError = (error: unknown) => {
    if (error instanceof ApiError && error.status === 422) setFieldError(error.message);
  };
  const failure =
    accept.isError && !(accept.error instanceof ApiError && accept.error.status === 422)
      ? problemText(accept.error)
      : null;

  return (
    <div className="mx-auto w-full max-w-[360px]">
      <h1 className="type-heading text-display leading-none">Join an organisation</h1>
      {failure ? (
        <div
          role="alert"
          className="mt-6 rounded-control border border-band-high bg-band-high-weak px-3 py-2.5 text-caption text-ink"
        >
          {failure.text}
          {failure.signIn ? (
            <Link
              href={signInHref}
              className="mt-2 block font-medium text-accent underline underline-offset-4"
            >
              Sign in and come back to this link
            </Link>
          ) : null}
        </div>
      ) : null}
      {me.isPending ? (
        <p role="status" className="mt-6 text-ink-3">
          Checking your session
        </p>
      ) : me.data ? (
        <div className="mt-3 flex flex-col gap-5">
          <p className="text-ink-2">
            You are signed in as <span className="font-medium text-ink">{me.data.email}</span>. The
            invitation must be for this email.
          </p>
          <Button
            variant="primary"
            className="w-full"
            pending={accept.isPending}
            onClick={() => {
              accept.mutate(undefined, {
                onSuccess: (r) => {
                  void joined(r.org_id);
                },
                onError,
              });
            }}
          >
            Accept invitation
          </Button>
          <button
            type="button"
            className="self-start text-caption font-medium text-accent underline underline-offset-4"
            onClick={() => {
              signOut.mutate(undefined, {
                onSettled: () => {
                  void me.refetch();
                },
              });
            }}
          >
            Not you? Sign out
          </button>
        </div>
      ) : (
        <form
          noValidate
          className="mt-3 flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (password.length < MIN_PASSWORD) {
              setFieldError(`Use at least ${String(MIN_PASSWORD)} characters.`);
              return;
            }
            accept.mutate(
              { password, display_name: name.trim() || null },
              {
                onSuccess: (r) => {
                  void joined(r.org_id);
                },
                onError,
              },
            );
          }}
        >
          <p className="mb-4 text-ink-2">
            Create your account to join. It uses the email address the invitation was sent to.
          </p>
          <Field label="Your name" hint="Shown to other members. Optional.">
            {({ id, describedBy }) => (
              <Input
                id={id}
                value={name}
                autoComplete="name"
                aria-describedby={describedBy}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="Password"
            hint={`At least ${String(MIN_PASSWORD)} characters. A few unrelated words work well.`}
            error={fieldError}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                type="password"
                value={password}
                autoComplete="new-password"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setPassword(e.target.value);
                  setFieldError(undefined);
                }}
              />
            )}
          </Field>
          <Button type="submit" variant="primary" pending={accept.isPending} className="w-full">
            Create account and join
          </Button>
          <Link
            href={signInHref}
            className="text-caption font-medium text-accent underline underline-offset-4"
          >
            I already have an account
          </Link>
        </form>
      )}
    </div>
  );
}
