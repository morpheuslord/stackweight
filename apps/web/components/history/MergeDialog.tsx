"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { Note } from "@/components/ui/Note";
import { QueryState } from "@/components/ui/QueryState";
import { useMerge, useMergePreview } from "@/lib/api/hooks/history";
import type { Branch, MergeChoices, MergeConflict } from "@/lib/api/types";
import { toast } from "@/lib/toast";
import { ChangePreview } from "./ChangePreview";

/** Joins two branches, after showing what it does and asking about what both changed. */
export function MergeDialog({
  base,
  projectId,
  branches,
  from: startFrom,
  into: startInto,
  onClose,
}: {
  base: string;
  projectId: string;
  branches: Branch[];
  from: string;
  into: string;
  onClose: () => void;
}) {
  const router = useRouter();
  const [from, setFrom] = useState(startFrom);
  const [into, setInto] = useState(startInto);
  const [choices, setChoices] = useState<MergeChoices>({});
  const [message, setMessage] = useState<string | null>(null);
  // Conflicts stay on screen once answered, so an answer can be changed.
  const [asked, setAsked] = useState<MergeConflict[]>([]);
  const preview = useMergePreview(projectId, { from, into, choices });
  const merge = useMerge(projectId);
  const same = from === into;
  const fresh = preview.data?.conflicts ?? [];
  if (fresh.some((c) => !asked.some((x) => x.what === c.what)))
    setAsked([...asked, ...fresh.filter((c) => !asked.some((x) => x.what === c.what))]);
  const open = asked.filter((c) => !choices[c.what]);
  const text = message ?? `Merge ${from} into ${into}`;
  const change = same ? null : preview.data?.change;
  const again = () => {
    setChoices({});
    setAsked([]);
  };
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={640}
        title="Merge a branch"
        description="Makes a new scan with both. The scans of the two branches stay as they are."
        footer={
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button
              variant="primary"
              pending={merge.isPending}
              disabled={same || !preview.isSuccess || open.length > 0}
              onClick={() => {
                merge.mutate(
                  { from, into, message: text.trim() || `Merge ${from} into ${into}`, choices },
                  {
                    onSuccess: (r) => {
                      toast({
                        title: r.scan
                          ? `Merged as scan #${String(r.scan.number)} on ${into}`
                          : `${from} is merged`,
                        tone: "ok",
                      });
                      onClose();
                      router.push(`${base}/scans`);
                    },
                  },
                );
              }}
            >
              Merge into {into}
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Merge">
              {({ id }) => (
                <Select
                  id={id}
                  value={from}
                  onChange={(e) => {
                    setFrom(e.target.value);
                    again();
                  }}
                >
                  {branches.map((b) => (
                    <option key={b.id}>{b.name}</option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Into">
              {({ id }) => (
                <Select
                  id={id}
                  value={into}
                  onChange={(e) => {
                    setInto(e.target.value);
                    again();
                  }}
                >
                  {branches.map((b) => (
                    <option key={b.id}>{b.name}</option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          {same ? (
            <Note>Choose two different branches.</Note>
          ) : (
            <QueryState query={preview} what="the merge" rows={3}>
              {asked.length ? (
                <div className="flex flex-col gap-3">
                  <p className="text-control text-ink-2" role="status">
                    {open.length
                      ? `Both branches changed ${asked.length === 1 ? "one thing" : `${String(asked.length)} things`}. Choose which one stays.`
                      : "Everything is settled."}
                  </p>
                  {asked.map((c) => (
                    <Conflict
                      key={c.what}
                      conflict={c}
                      from={from}
                      into={into}
                      choice={choices[c.what]}
                      onChoose={(side) => {
                        setChoices({ ...choices, [c.what]: side });
                      }}
                    />
                  ))}
                </div>
              ) : null}
              {change ? <ChangePreview title={`What it does to ${into}`} change={change} /> : null}
            </QueryState>
          )}
          <Field label="Message">
            {({ id }) => (
              <Input
                id={id}
                value={text}
                maxLength={500}
                onChange={(e) => {
                  setMessage(e.target.value);
                }}
              />
            )}
          </Field>
          <ErrorNote error={merge.error} />
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Conflict({
  conflict: c,
  from,
  into,
  choice,
  onChoose,
}: {
  conflict: MergeConflict;
  from: string;
  into: string;
  choice: "ours" | "theirs" | undefined;
  onChoose: (side: "ours" | "theirs") => void;
}) {
  return (
    <fieldset>
      <legend className="font-medium">{c.what === "load" ? "Load definition" : c.what}</legend>
      <p className="mt-0.5 mb-2 text-caption text-ink-2">{c.detail}</p>
      <div className="hx-choices">
        {(
          [
            ["ours", into, c.ours],
            ["theirs", from, c.theirs],
          ] as const
        ).map(([side, name, text]) => (
          <label key={side} className="hx-choice">
            <input
              type="radio"
              className="radio"
              name={`conflict-${c.what}`}
              checked={choice === side}
              onChange={() => {
                onChoose(side);
              }}
            />
            <span className="min-w-0">
              From {name}
              <small>{text}</small>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
