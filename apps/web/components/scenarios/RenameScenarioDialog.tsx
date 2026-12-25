"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";

const LONGEST = 200;

/** Another name for the open scenario. What it changes stays as it is. */
export function RenameScenarioDialog({
  name: before,
  busy,
  error,
  onRename,
  onClose,
}: {
  name: string;
  busy: boolean;
  error: Error | null;
  onRename: (name: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(before);
  const [tried, setTried] = useState(false);
  const problem = name.trim() ? undefined : "Give it a name.";
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent title={`Rename ${before}`} description="What it changes stays as it is.">
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (problem) return;
            if (name.trim() === before) onClose();
            else onRename(name.trim());
          }}
        >
          <Field label="Name" error={tried ? problem : undefined}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                autoFocus
                autoComplete="off"
                maxLength={LONGEST}
                value={name}
                aria-describedby={describedBy}
                aria-invalid={invalid || undefined}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <ErrorNote error={error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="primary" pending={busy}>
              Rename
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
