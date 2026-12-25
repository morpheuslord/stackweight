"use client";

import { X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { useTag } from "@/lib/api/hooks/history";
import type { ScanSummary } from "@/lib/api/types";
import { nameProblem } from "@/lib/history/names";

/** Names on one scan. A name sits on one scan at a time, so using it again moves it. */
export function TagDialog({
  projectId,
  scan,
  onClose,
}: {
  projectId: string;
  scan: ScanSummary;
  onClose: () => void;
}) {
  const tag = useTag(projectId);
  const [tags, setTags] = useState(scan.tags.filter((t) => t !== "live"));
  const [name, setName] = useState("");
  const [error, setError] = useState<string>();
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title={`Tags of scan #${String(scan.number)}`}
        description="A tag is a name for one scan, such as v2.1. Compare with it by name. Using a name again moves it here."
      >
        <div className="flex flex-col gap-4">
          {tags.length ? (
            <ul className="flex flex-wrap gap-2" aria-label="Tags">
              {tags.map((t) => (
                <li key={t} className="hx-tag !inline-flex !h-7 items-center gap-1 !pr-1">
                  {t}
                  <button
                    type="button"
                    className="icon-btn !size-5"
                    aria-label={`Remove tag ${t}`}
                    onClick={() => {
                      tag.mutate(
                        { name: t, scan: null },
                        {
                          onSuccess: () => {
                            setTags((all) => all.filter((x) => x !== t));
                          },
                        },
                      );
                    }}
                  >
                    <X aria-hidden size={12} />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-control text-ink-3">No tags yet.</p>
          )}
          <form
            noValidate
            className="flex items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              const wanted = name.trim();
              const problem = nameProblem(wanted, tags);
              if (problem) {
                setError(problem);
                return;
              }
              tag.mutate(
                { name: wanted, scan: scan.id },
                {
                  onSuccess: () => {
                    setTags((all) => [...all, wanted]);
                    setName("");
                  },
                },
              );
            }}
          >
            <Field label="New tag" className="flex-1" error={error}>
              {({ id, describedBy, invalid }) => (
                <Input
                  id={id}
                  autoFocus
                  autoComplete="off"
                  placeholder="v2.1"
                  value={name}
                  aria-describedby={describedBy}
                  aria-invalid={invalid || undefined}
                  onChange={(e) => {
                    setName(e.target.value);
                    setError(undefined);
                  }}
                />
              )}
            </Field>
            <Button type="submit" className="!h-9" pending={tag.isPending}>
              Add tag
            </Button>
          </form>
          <ErrorNote error={tag.error} />
          <div className="flex justify-end border-t border-line pt-4">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
