"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/errors";
import { useDeleteBranch, useUpdateBranch } from "@/lib/api/hooks/history";
import type { Branch } from "@/lib/api/types";
import { nameProblem } from "@/lib/history/names";
import { plural } from "@/lib/history/format";
import { toast } from "@/lib/toast";

export function RenameBranchDialog({
  projectId,
  branch,
  taken,
  onClose,
}: {
  projectId: string;
  branch: Branch;
  taken: string[];
  onClose: () => void;
}) {
  const update = useUpdateBranch(projectId);
  const [name, setName] = useState(branch.name);
  const [tried, setTried] = useState(false);
  const problem = nameProblem(
    name.trim(),
    taken.filter((t) => t !== branch.name),
  );
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent title={`Rename ${branch.name}`} description="Its scans stay as they are.">
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setTried(true);
            if (problem) return;
            if (name.trim() === branch.name) {
              onClose();
              return;
            }
            update.mutate(
              { id: branch.id, name: name.trim() },
              {
                onSuccess: (b) => {
                  toast({ title: `The branch is called ${b.name} now`, tone: "ok" });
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
                value={name}
                aria-describedby={describedBy}
                aria-invalid={invalid || undefined}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <p className="text-caption text-ink-3">
            A repo that pushes to it keeps the old name until you run <code>stackweight pull</code>{" "}
            there.
          </p>
          <ErrorNote error={update.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="primary" pending={update.isPending}>
              Rename
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function DeleteBranchDialog({
  projectId,
  branch,
  onClose,
}: {
  projectId: string;
  branch: Branch;
  onClose: () => void;
}) {
  const remove = useDeleteBranch(projectId);
  const only = branch.state !== "merged" && branch.ahead > 0;
  const refused = remove.error instanceof ApiError && remove.error.code === "not_merged";
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title={`Delete ${branch.name}?`}
        description="Only the branch goes. Its scans stay in the project, and scans that came from it keep their history."
        footer={
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button
              variant="danger"
              pending={remove.isPending}
              onClick={() => {
                remove.mutate(
                  { id: branch.id, force: only || refused },
                  {
                    onSuccess: () => {
                      toast({ title: `${branch.name} is deleted`, tone: "ok" });
                      onClose();
                    },
                  },
                );
              }}
            >
              Delete branch
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-3">
          <p className="text-control text-ink-2">
            {only
              ? `${plural(branch.ahead, "scan is", "scans are")} on no other branch. They will show as "deleted branch" in the history.`
              : "Everything on it is on another branch too."}
          </p>
          {refused ? null : <ErrorNote error={remove.error} />}
        </div>
      </DialogContent>
    </Dialog>
  );
}
