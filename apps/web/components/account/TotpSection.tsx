"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Field, Input } from "@/components/ui/Field";
import { errorMessage } from "@/lib/api/errors";
import { useTotpConfirm, useTotpDisable, useTotpSetup } from "@/lib/api/hooks/auth";
import { groupSecret, secretFromUri } from "@/lib/totp";

function CodeField({
  label,
  hint,
  error,
  value,
  onChange,
  allowRecovery = false,
}: {
  label: string;
  hint: string;
  error: string | undefined;
  value: string;
  onChange: (v: string) => void;
  allowRecovery?: boolean;
}) {
  return (
    <Field label={label} hint={hint} error={error} className="w-[240px]">
      {({ id, describedBy, invalid }) => (
        <Input
          id={id}
          value={value}
          inputMode={allowRecovery ? "text" : "numeric"}
          autoComplete="one-time-code"
          spellCheck={false}
          aria-describedby={describedBy}
          aria-invalid={invalid}
          className="type-figure tracking-[0.2em]"
          onChange={(e) => {
            onChange(
              allowRecovery
                ? e.target.value.slice(0, 64)
                : e.target.value.replace(/\D/g, "").slice(0, 6),
            );
          }}
        />
      )}
    </Field>
  );
}

/** Enrol an authenticator app: secret and recovery codes, then a code to prove it works. */
function Enrol({ onDone }: { onDone: () => void }) {
  const setup = useTotpSetup();
  const confirm = useTotpConfirm();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | undefined>();
  const data = setup.data;
  if (!data) {
    return (
      <div className="flex flex-col items-start gap-2">
        <Button
          variant="primary"
          pending={setup.isPending}
          onClick={() => {
            setup.mutate();
          }}
        >
          Set up an authenticator app
        </Button>
        {setup.isError ? (
          <p role="alert" className="text-caption text-band-high">
            {errorMessage(setup.error)}
          </p>
        ) : null}
      </div>
    );
  }
  const secret = secretFromUri(data.secret_uri);
  return (
    <ol className="flex flex-col gap-5">
      <li className="flex flex-col gap-2">
        <h3 className="type-heading text-h3">1. Add Stackweight to your app</h3>
        <p className="text-caption text-ink-2">
          In your authenticator app, add an account and type this key. On a phone with the app, the
          setup link opens it directly.
        </p>
        {secret ? (
          <p className="type-figure text-h1 tracking-[0.08em] text-ink" aria-label="Setup key">
            {groupSecret(secret)}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {secret ? <CopyButton size="sm" text={secret} label="Copy key" /> : null}
          <CopyButton size="sm" text={data.secret_uri} label="Copy setup link" />
        </div>
      </li>
      <li className="flex flex-col gap-2">
        <h3 className="type-heading text-h3">2. Save your recovery codes</h3>
        <p className="text-caption text-ink-2">
          Each code signs you in once if you lose the app. They are shown only now. Keep them in a
          password manager.
        </p>
        <CodeBlock label="Recovery codes" className="max-w-[420px] columns-2">
          {data.recovery_codes.join("\n")}
        </CodeBlock>
        <CopyButton
          size="sm"
          text={data.recovery_codes.join("\n")}
          label="Copy recovery codes"
          className="self-start"
        />
      </li>
      <li className="flex flex-col gap-2">
        <h3 className="type-heading text-h3">3. Enter a code from the app</h3>
        <form
          noValidate
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!/^\d{6}$/.test(code)) {
              setError("Enter the six digits the app shows.");
              return;
            }
            confirm.mutate(code, {
              onSuccess: onDone,
              onError: (err) => {
                setError(errorMessage(err));
              },
            });
          }}
        >
          <CodeField
            label="Six-digit code"
            hint="The code changes every 30 seconds."
            error={error}
            value={code}
            onChange={(v) => {
              setCode(v);
              setError(undefined);
            }}
          />
          <Button type="submit" variant="primary" pending={confirm.isPending} className="mb-6">
            Turn on two-step sign-in
          </Button>
        </form>
      </li>
    </ol>
  );
}

function Disable() {
  const disable = useTotpDisable();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | undefined>();
  return (
    <form
      noValidate
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (code.trim().length < 6) {
          setError("Enter a code from the app, or a recovery code.");
          return;
        }
        disable.mutate(code.trim(), {
          onError: (err) => {
            setError(errorMessage(err));
          },
        });
      }}
    >
      <CodeField
        label="Code to confirm"
        hint="A code from the app, or a recovery code."
        error={error}
        value={code}
        allowRecovery
        onChange={(v) => {
          setCode(v);
          setError(undefined);
        }}
      />
      <Button type="submit" variant="danger" pending={disable.isPending} className="mb-6">
        Turn off two-step sign-in
      </Button>
    </form>
  );
}

/** TOTP status, enrolment and removal. */
export function TotpSection({ enabled, onEnrolled }: { enabled: boolean; onEnrolled: () => void }) {
  return enabled ? (
    <div className="flex flex-col gap-3">
      <p className="text-ink-2">
        Two-step sign-in is <span className="font-medium text-band-low">on</span>. Signing in asks
        for a code from your authenticator app after your password.
      </p>
      <Disable />
    </div>
  ) : (
    <div className="flex flex-col gap-3">
      <p className="text-ink-2">
        Two-step sign-in is <span className="font-medium text-ink">off</span>. Turn it on to ask for
        a code from an authenticator app after your password.
      </p>
      <Enrol onDone={onEnrolled} />
    </div>
  );
}
