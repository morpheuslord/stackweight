"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input, Select } from "@/components/ui/Field";
import { QueryState } from "@/components/ui/QueryState";
import { useBranches, useChange, useRestore } from "@/lib/api/hooks/history";
import type { ScanSummary } from "@/lib/api/types";
import { scanTitle } from "@/lib/history/format";
import { toast } from "@/lib/toast";
import { ChangePreview } from "./ChangePreview";

/** Makes an earlier scan the newest one again. Nothing in the history is deleted. */
export function RestoreDialog({
  base,
  projectId,
  scan,
  onClose,
}: {
  base: string;
  projectId: string;
  scan: ScanSummary;
  onClose: () => void;
}) {
  const router = useRouter();
  const branches = useBranches(projectId);
  const open = (branches.data ?? []).filter((b) => b.state === "open" && b.head);
  const [picked, setBranch] = useState<string | null>(null);
  const branch = picked ?? open.find((b) => b.protected)?.name ?? "main";
  const head = open.find((b) => b.name === branch)?.head ?? null;
  const n = String(scan.number);
  // Priced with today's prices and load, because that is what the new scan will cost.
  const preview = useChange(projectId, head ? String(head.number) : "", n, true);
  const restore = useRestore(projectId);
  const [message, setMessage] = useState(`Bring back scan #${n}`);
  const change = preview.data?.state === "done" ? preview.data.change : null;
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        width={620}
        title="Bring a version back"
        description={`Makes a new scan with the same resources as scan #${n}, ${scanTitle(scan)}. Nothing in the history is deleted, and your real infrastructure isn't touched.`}
        footer={
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button
              variant="primary"
              pending={restore.isPending}
              onClick={() => {
                restore.mutate(
                  { scan: scan.id, branch, message: message.trim() },
                  {
                    onSuccess: (made) => {
                      toast({
                        title: `Scan #${n} is back as scan #${String(made.number)}`,
                        tone: "ok",
                      });
                      onClose();
                      router.push(`${base}/scans`);
                    },
                  },
                );
              }}
            >
              Bring scan #{n} back
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-4">
          <QueryState
            query={preview.data?.state === "pending" ? { ...preview, isPending: true } : preview}
            what="the difference"
            rows={3}
          >
            {change && head ? (
              <ChangePreview title={`Against scan #${String(head.number)}`} change={change}>
                <p className="border-t border-line px-3.5 py-2.5 text-caption text-ink-3">
                  Priced with today&apos;s prices and load.
                </p>
              </ChangePreview>
            ) : null}
          </QueryState>
          {open.length > 1 ? (
            <Field label="Onto branch">
              {({ id }) => (
                <Select
                  id={id}
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                  }}
                >
                  {open.map((b) => (
                    <option key={b.id}>{b.name}</option>
                  ))}
                </Select>
              )}
            </Field>
          ) : null}
          <Field label="Message">
            {({ id }) => (
              <Input
                id={id}
                value={message}
                maxLength={500}
                onChange={(e) => {
                  setMessage(e.target.value);
                }}
              />
            )}
          </Field>
          <ErrorNote error={restore.error} />
        </div>
      </DialogContent>
    </Dialog>
  );
}
