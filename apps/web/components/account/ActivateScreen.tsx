"use client";

import { CircleCheck, CircleX, Terminal } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { useAnswerDevice, useDevice } from "@/lib/api/hooks/history";
import { ago } from "@/lib/format";
import { now } from "@/lib/now";

/** Letters and digits in two groups of four, however they were typed or pasted. */
export function codeText(typed: string): string {
  const plain = typed
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, 8);
  return plain.length > 4 ? `${plain.slice(0, 4)}-${plain.slice(4)}` : plain;
}

/**
 * Signs in a terminal that shows a short code. The code is always typed here and never read
 * from the address, so that nobody can be sent a link that lets a stranger's terminal in.
 */
export function ActivateScreen() {
  const [code, setCode] = useState("");
  const [totp, setTotp] = useState("");
  const [changes, setChanges] = useState(false);
  const [tried, setTried] = useState(false);
  const device = useDevice();
  const answer = useAnswerDevice();
  const found = device.data;
  const start = () => {
    device.reset();
    answer.reset();
    setCode("");
    setTotp("");
    setChanges(false);
    setTried(false);
  };
  if (answer.isSuccess) {
    const allowed = answer.variables.approve;
    return (
      <Sheet>
        <div className="flex flex-col items-center gap-3 text-center" role="status">
          {allowed ? (
            <CircleCheck aria-hidden size={34} strokeWidth={1.5} />
          ) : (
            <CircleX aria-hidden size={34} strokeWidth={1.5} />
          )}
          <h1 className="type-heading text-h1">
            {allowed ? "Your terminal is signed in" : "Nothing was signed in"}
          </h1>
          <p className="max-w-[40ch] text-ink-2">
            {allowed
              ? "Go back to it and carry on. You can close this page."
              : "The code is used up. If you didn't start this yourself, there is nothing more to do."}
          </p>
          {allowed ? (
            <p className="text-caption text-ink-3">
              Its key is listed under{" "}
              <Link className="link" href="/account">
                your account
              </Link>
              , where you can take it back.
            </p>
          ) : (
            <Button onClick={start}>Enter another code</Button>
          )}
        </div>
      </Sheet>
    );
  }
  if (found) {
    const decide = (approve: boolean) => {
      if (approve && found.needs_totp && totp.length < 6) {
        setTried(true);
        return;
      }
      answer.mutate({
        code,
        approve,
        ...(approve && totp ? { totp } : {}),
        ...(approve && changes ? { changes } : {}),
      });
    };
    return (
      <Sheet>
        <h1 className="type-heading text-h1">Let this terminal in?</h1>
        <dl className="hx-pairs mt-4">
          <div>
            <dt>It calls itself</dt>
            <dd className="font-medium break-words text-ink">{found.client_name}</dd>
          </div>
          <div>
            <dt>Asked</dt>
            <dd>{ago(found.asked_at, now())}</dd>
          </div>
          {found.client_ip ? (
            <div>
              <dt>From</dt>
              <dd className="font-mono text-[13px]">{found.client_ip}</dd>
            </div>
          ) : null}
          <div>
            <dt>Code</dt>
            <dd className="font-mono">{code}</dd>
          </div>
        </dl>
        <Note tone="warn" className="mt-4">
          Only allow it if you ran <code>stackweight login</code> yourself just now. It will be able
          to push scans to your projects as you.
        </Note>
        {found.asks_changes && found.may_change ? (
          <label className="mt-4 flex cursor-pointer items-start gap-2.5 rounded-control border border-line p-3 text-control">
            <input
              type="checkbox"
              className="mt-0.5 size-4 flex-none"
              checked={changes}
              onChange={(e) => {
                setChanges(e.target.checked);
              }}
            />
            <span>
              <span className="block font-medium">Also let it change projects</span>
              <span className="block text-caption text-ink-3">
                Their name, settings and deployments, and which scan is live, wherever your role
                allows that. It can&apos;t delete a project or change who has access.
              </span>
            </span>
          </label>
        ) : found.asks_changes ? (
          <p className="mt-4 text-caption text-ink-2">
            It also asks to change projects. Your role doesn&apos;t allow that, so it won&apos;t be
            able to.
          </p>
        ) : null}
        {found.needs_totp ? (
          <Field
            label="Code from your authenticator app"
            className="mt-4"
            error={tried && totp.length < 6 ? "Enter the 6 digits." : undefined}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={totp}
                inputMode="numeric"
                autoComplete="one-time-code"
                aria-describedby={describedBy}
                aria-invalid={invalid || undefined}
                onChange={(e) => {
                  setTotp(e.target.value.replace(/\D/g, "").slice(0, 6));
                }}
              />
            )}
          </Field>
        ) : null}
        <div className="mt-4">
          <ErrorNote error={answer.error} />
        </div>
        <div className="mt-5 flex gap-2">
          <Button
            variant="primary"
            className="flex-1"
            pending={answer.isPending && answer.variables.approve}
            onClick={() => {
              decide(true);
            }}
          >
            Allow
          </Button>
          <Button
            className="flex-1"
            pending={answer.isPending && !answer.variables.approve}
            onClick={() => {
              decide(false);
            }}
          >
            Don&apos;t allow
          </Button>
        </div>
      </Sheet>
    );
  }
  const whole = code.length === 9;
  return (
    <Sheet>
      <Terminal aria-hidden size={26} strokeWidth={1.5} />
      <h1 className="type-heading mt-3 text-h1">Connect a terminal</h1>
      <p className="mt-1.5 text-ink-2">Type the code your terminal shows.</p>
      <form
        noValidate
        className="mt-5 flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (whole)
            device.mutate(code, {
              onSuccess: () => {
                setTried(false);
              },
            });
        }}
      >
        <Field
          label="Code"
          error={tried && !whole ? "The code has 8 letters and digits." : undefined}
        >
          {({ id, describedBy, invalid }) => (
            <Input
              id={id}
              autoFocus
              value={code}
              className="hx-code"
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              placeholder="ABCD-2345"
              aria-describedby={describedBy}
              aria-invalid={invalid || undefined}
              onChange={(e) => {
                setCode(codeText(e.target.value));
                device.reset();
              }}
            />
          )}
        </Field>
        <ErrorNote error={device.error} />
        <Button type="submit" variant="primary" pending={device.isPending}>
          Continue
        </Button>
      </form>
      <p className="mt-4 text-caption text-ink-3">
        No code yet? Run <code>stackweight login</code> on the machine you want to connect.
      </p>
    </Sheet>
  );
}

function Sheet({ children }: { children: React.ReactNode }) {
  return (
    <main id="main" className="page grid place-items-center pt-10 sm:pt-20">
      <section className="sheet w-full max-w-[440px] p-7">{children}</section>
    </main>
  );
}
