"use client";

import { MailCheck, Send } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { Panel } from "@/components/ui/Panel";
import { QueryState } from "@/components/ui/QueryState";
import { useMailStatus, useSendTestMail } from "@/lib/api/hooks/admin";

const PROVIDER: Record<string, string> = {
  none: "Off",
  smtp: "SMTP server",
  gmail: "Gmail",
  resend: "Resend",
};

const EMAIL = /^[^@\s]+@[^@\s]+$/;

/**
 * How this server sends mail (invitations, password resets) and a button to send a test
 * message. The settings themselves are environment variables on the server.
 */
export function MailPanel() {
  const status = useMailStatus();
  const test = useSendTestMail();
  const [to, setTo] = useState("");
  const [error, setError] = useState<string | undefined>();
  const m = status.data;
  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <Panel
        title="Outgoing mail"
        description="Set with MAIL_PROVIDER and its variables on the server. See Deploy, Email in the docs."
        actions={
          m ? (
            m.enabled ? (
              <Badge tone="low" dot>
                sending
              </Badge>
            ) : (
              <Badge dashed>off</Badge>
            )
          ) : null
        }
      >
        <QueryState query={status} what="the mail settings">
          {m ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2.5 text-control">
              <dt className="text-ink-3">Provider</dt>
              <dd className="font-medium">{PROVIDER[m.provider] ?? m.provider}</dd>
              <dt className="text-ink-3">Sender</dt>
              <dd className="font-mono text-[12.5px]">{m.sender ?? "not set"}</dd>
              {m.smtp_host ? (
                <>
                  <dt className="text-ink-3">Server</dt>
                  <dd className="font-mono text-[12.5px]">
                    {m.smtp_host}
                    {m.smtp_port ? `:${String(m.smtp_port)}` : ""}
                    {m.smtp_security ? ` · ${m.smtp_security}` : ""}
                  </dd>
                </>
              ) : null}
              <dt className="text-ink-3">Password reset</dt>
              <dd>
                {m.password_reset
                  ? "On: the sign-in page offers Forgot it?"
                  : "Off: people ask an admin, who runs stackweight-server reset-password"}
              </dd>
            </dl>
          ) : null}
        </QueryState>
        {m && !m.enabled ? (
          <Note className="mt-4">
            Mail is off, so invitations show a link to copy and passwords are reset from the command
            line. Set MAIL_PROVIDER to smtp, gmail or resend to turn it on.
          </Note>
        ) : null}
      </Panel>
      <Panel
        title="Send a test email"
        description="Checks the settings end to end. Leave the address blank to send it to yourself."
      >
        <form
          noValidate
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            const value = to.trim();
            if (value && !EMAIL.test(value)) {
              setError("Enter an email address, for example name@company.com.");
              return;
            }
            test.mutate(value || undefined);
          }}
        >
          <Field label="Send to" error={error}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                type="email"
                value={to}
                placeholder="you, by default"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setTo(e.target.value);
                  setError(undefined);
                  test.reset();
                }}
              />
            )}
          </Field>
          <div>
            <Button
              type="submit"
              variant="primary"
              pending={test.isPending}
              disabled={m ? !m.enabled : true}
            >
              <Send aria-hidden size={13} />
              Send test email
            </Button>
          </div>
          {test.data ? (
            test.data.sent ? (
              <div role="status" className="note ok">
                <MailCheck aria-hidden size={15} />
                <span>
                  Sent through {PROVIDER[test.data.provider] ?? test.data.provider} to{" "}
                  <span className="font-medium">{test.data.to}</span>. Check that inbox, and spam.
                </span>
              </div>
            ) : (
              <Note tone="err" role="alert">
                Not sent to {test.data.to}. {test.data.error ?? "The provider gave no reason."}
              </Note>
            )
          ) : null}
          <ErrorNote error={test.error} />
        </form>
      </Panel>
    </div>
  );
}
