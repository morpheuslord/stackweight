"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import type { Accepted, AcceptedProblem, SecurityProblem } from "@/lib/api/security-source";
import { shortDate } from "@/lib/format";

/** What it takes to say that a problem stays, and to take that back. */
export interface Leaving {
  busy: boolean;
  leave: (said: Accepted, done: () => void) => void;
  takeBack: (key: string) => void;
}

/** Fewest letters that count as a reason, as on the server. */
const REASON = 3;

/** The way to say that a problem may stay as it is: why, and until when. */
export function LeaveIt({ problem, leaving }: { problem: SecurityProblem; leaving: Leaving }) {
  const [asked, setAsked] = useState(false);
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const close = () => {
    setAsked(false);
  };
  if (!asked)
    return (
      <Button
        size="sm"
        className="mt-2.5"
        aria-label={`Leave it as it is: ${problem.title}`}
        onClick={() => {
          setAsked(true);
        }}
      >
        Leave it as it is
      </Button>
    );
  return (
    <form
      className="mt-3 grid max-w-[75ch] items-start gap-3 sm:grid-cols-[1fr_auto]"
      onSubmit={(e) => {
        e.preventDefault();
        const { key, title, action } = problem;
        const said = { key, title, action, reason: reason.trim(), until: until || null };
        leaving.leave({ ...said, with_code: false }, close);
      }}
    >
      <Field label="Why it may stay" hint="Everybody in the project sees this.">
        {({ id, describedBy }) => (
          <Input
            id={id}
            aria-describedby={describedBy}
            autoFocus
            maxLength={500}
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Until" hint="Empty for as long as nothing changes.">
        {({ id, describedBy }) => (
          <Input
            id={id}
            aria-describedby={describedBy}
            type="date"
            value={until}
            onChange={(e) => {
              setUntil(e.target.value);
            }}
          />
        )}
      </Field>
      <div className="flex gap-2 sm:col-span-2">
        <Button
          type="submit"
          size="sm"
          variant="primary"
          disabled={leaving.busy || reason.trim().length < REASON}
        >
          Leave it
        </Button>
        <Button size="sm" onClick={close}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** A problem that stays as it is, with who can take that back. */
export function Left({ row, leaving }: { row: AcceptedProblem; leaving: Leaving | undefined }) {
  const { problem, reason, until } = row;
  return (
    <li className="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-line px-[18px] py-3 last:border-b-0">
      <div className="min-w-0 flex-1 basis-56">
        <h3 className="font-medium break-words">{problem.title}</h3>
        <p className="text-control text-ink-2">
          {reason}
          {until ? ` (until ${shortDate(until)})` : null}
        </p>
      </div>
      {row.with_code ? (
        <p className="text-caption text-ink-3">In the file next to the code</p>
      ) : leaving ? (
        <Button
          size="sm"
          disabled={leaving.busy}
          aria-label={`Show it as a problem again: ${problem.title}`}
          onClick={() => {
            leaving.takeBack(problem.key);
          }}
        >
          Show it again
        </Button>
      ) : null}
    </li>
  );
}
