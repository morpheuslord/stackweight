"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CopyButton } from "@/components/ui/CopyButton";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { CHANNELS, addresses, channelProblem } from "@/lib/alerts";
import type { AlertChannel, AlertChannelKind } from "@/lib/api/alerts-source";
import { useAddChannel, usePatchChannel } from "@/lib/api/hooks/alerts";
import { toast } from "@/lib/toast";

const ORDER: AlertChannelKind[] = ["email", "slack", "webhook"];

/** The key a webhook is signed with. The server never shows it again. */
export function SigningKey({ value }: { value: string }) {
  return (
    <div role="status" className="rounded-panel border-2 border-band-low bg-band-low-weak p-4">
      <p className="font-semibold text-ink">The signing key of this webhook</p>
      <p className="mt-1 text-caption text-ink-2">
        Copy it now. It is shown once. Your program checks with it that a message is from here.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <code
          data-testid="signing-key"
          className="min-w-0 flex-1 truncate rounded-control border border-line bg-surface px-3 py-2 text-caption text-ink"
        >
          {value}
        </code>
        <CopyButton text={value} label="Copy key" size="sm" />
      </div>
    </div>
  );
}

/** Add a place alerts go to, or change its name and address. */
export function ChannelDialog({
  projectId,
  channel,
  mail,
  onClose,
}: {
  projectId: string;
  channel: AlertChannel | null;
  mail: boolean;
  onClose: () => void;
}) {
  const add = useAddChannel(projectId);
  const patch = usePatchChannel(projectId);
  const [kind, setKind] = useState<AlertChannelKind>(channel?.kind ?? (mail ? "email" : "slack"));
  const [name, setName] = useState(channel?.name ?? "");
  const [to, setTo] = useState(channel?.emails.join(", ") ?? "");
  const [tried, setTried] = useState(false);
  const words = CHANNELS[kind];
  // A saved address is not shown again, so an empty field keeps it.
  const kept = channel !== null && kind !== "email" && !to.trim();
  const problem = kept ? undefined : channelProblem(kind, to);
  const saved = add.data ?? patch.data;
  const close = (o: boolean) => {
    if (!o) onClose();
  };
  if (saved?.signing_key)
    return (
      <Dialog open onOpenChange={close}>
        <DialogContent title={`${saved.channel.name} is saved`}>
          <div className="flex flex-col gap-4">
            <SigningKey value={saved.signing_key} />
            <Button variant="primary" className="self-end" onClick={onClose}>
              Done
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    );
  const done = () => {
    toast({ title: channel ? "Saved" : "Added. Send a test to check it", tone: "ok" });
  };
  return (
    <Dialog open onOpenChange={close}>
      <DialogContent
        title={channel ? `Change ${channel.name}` : "Add a place"}
        description="Every alert of this project goes there."
      >
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (problem) return;
            const title = name.trim() || words.title;
            const where = kept
              ? {}
              : kind === "email"
                ? { emails: addresses(to) }
                : { url: to.trim() };
            if (channel)
              patch.mutate(
                { id: channel.id, patch: { name: title, ...where } },
                {
                  onSuccess: () => {
                    done();
                    onClose();
                  },
                },
              );
            else
              add.mutate(
                { kind, name: title, ...where },
                {
                  onSuccess: (s) => {
                    done();
                    if (!s.signing_key) onClose();
                  },
                },
              );
          }}
        >
          {channel ? null : (
            <fieldset className="field">
              <legend className="field-label">Kind</legend>
              <div className="flex flex-col gap-1.5">
                {ORDER.map((k) => (
                  <label
                    key={k}
                    className={`flex cursor-pointer items-start gap-3 rounded-control border px-3.5 py-2.5 ${k === kind ? "border-ink" : "border-line-2"}`}
                  >
                    <input
                      type="radio"
                      name="channel-kind"
                      className="mt-1 accent-[var(--ink)]"
                      checked={k === kind}
                      onChange={() => {
                        setKind(k);
                        setTo("");
                        setTried(false);
                      }}
                    />
                    <span>
                      <span className="block font-medium">{CHANNELS[k].title}</span>
                      <span className="block text-caption text-ink-3">{CHANNELS[k].about}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {kind === "email" && !mail ? (
            <Note tone="warn">
              This server can&apos;t send mail yet. An administrator sets it up with MAIL_PROVIDER.
            </Note>
          ) : null}
          <Field
            label={words.field}
            hint={
              channel && kind !== "email"
                ? `Now at ${channel.host ?? "an address"}. Leave it empty to keep it.`
                : kind === "email"
                  ? "Separate several with commas."
                  : "It is stored encrypted and never shown again."
            }
            error={tried ? problem : undefined}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={to}
                placeholder={words.example}
                autoComplete="off"
                spellCheck={false}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setTo(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Name" hint="As the history shows it.">
            {({ id, describedBy }) => (
              <Input
                id={id}
                value={name}
                maxLength={100}
                placeholder={words.title}
                aria-describedby={describedBy}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <ErrorNote error={add.error ?? patch.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" pending={add.isPending || patch.isPending}>
              {channel ? "Save" : "Add"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
