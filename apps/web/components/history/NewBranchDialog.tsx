"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { CodeBlock } from "@/components/ui/CodeBlock";
import { CopyButton } from "@/components/ui/CopyButton";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { useBranches, useCreateBranch } from "@/lib/api/hooks/history";
import type { ScanSummary } from "@/lib/api/types";
import { scanOption } from "@/lib/history/format";
import { nameProblem } from "@/lib/history/names";
import { toast } from "@/lib/toast";

/** Starts a branch from any scan. The command that does the same is shown beside it. */
export function NewBranchDialog({
  projectId,
  scans,
  from,
  onClose,
}: {
  projectId: string;
  scans: ScanSummary[];
  from: ScanSummary | undefined;
  onClose: () => void;
}) {
  const branches = useBranches(projectId);
  const create = useCreateBranch(projectId);
  const ready = scans.filter((s) => s.status === "done");
  const [name, setName] = useState("");
  const [start, setStart] = useState(from?.id ?? ready[0]?.id ?? "");
  const [tried, setTried] = useState(false);
  const problem = nameProblem(
    name.trim(),
    (branches.data ?? []).map((b) => b.name),
  );
  const command = `stackweight switch -c ${name.trim() || "try-something"}`;
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={560}
        title="New branch"
        description="Scans you send to it leave main as it is, until you merge."
      >
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (problem || !start) return;
            create.mutate(
              { name: name.trim(), from: start },
              {
                onSuccess: (b) => {
                  toast({ title: `Branch ${b.name} is ready`, tone: "ok" });
                  onClose();
                },
              },
            );
          }}
        >
          <Field label="Name" error={tried ? (problem ?? undefined) : undefined}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                autoFocus
                autoComplete="off"
                spellCheck={false}
                placeholder="try-ansible"
                value={name}
                aria-describedby={describedBy}
                aria-invalid={invalid || undefined}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="Start from"
            hint="Your next scan on the branch can be in another framework. main keeps its own."
          >
            {({ id, describedBy }) => (
              <Select
                id={id}
                value={start}
                aria-describedby={describedBy}
                onChange={(e) => {
                  setStart(e.target.value);
                }}
              >
                {ready.map((s) => (
                  <option key={s.id} value={s.id}>
                    {scanOption(s)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <span className="text-caption text-ink-3">The same from your terminal</span>
              <CopyButton text={command} label="Copy" size="sm" variant="ghost" />
            </div>
            <CodeBlock label="Command">{command}</CodeBlock>
          </div>
          <ErrorNote error={create.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="primary" pending={create.isPending}>
              Create branch
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
