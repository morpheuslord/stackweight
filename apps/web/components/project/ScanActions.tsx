"use client";

import { FileCode2, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/Menu";
import { useMe } from "@/lib/api/hooks/auth";
import { useDeleteScan, useRenameScan } from "@/lib/api/hooks/projects";
import type { Project, ScanSummary } from "@/lib/api/types";
import { toast } from "@/lib/toast";

/** What the caller may do to one scan. The server checks every request again. */
export function scanAbilities(
  project: Pick<Project, "my_permissions">,
  scan: Pick<ScanSummary, "created_by_user_id">,
  meId: string | undefined,
): { rename: boolean; edit: boolean; remove: boolean } {
  const can = (p: Project["my_permissions"][number]) => project.my_permissions.includes(p);
  const uploader = meId !== undefined && scan.created_by_user_id === meId;
  return {
    rename: can("scan.update"),
    edit: can("scan.create"),
    remove: can("scan.delete") || (uploader && can("scan.create")),
  };
}

/**
 * The row menu of a scan: Rename, Edit files and Delete, each shown only when the caller's
 * role allows it. Rendered in the Scans table and in the scan workspace header.
 */
export function ScanMenu({
  base,
  project,
  scan,
  scans,
  compact = false,
  before,
}: {
  /** The project's path, `/<org>/p/<slug>`. */
  base: string;
  project: Project;
  scan: ScanSummary;
  /** The project's scans, for "edited from" names in the delete dialog. */
  scans?: ScanSummary[];
  compact?: boolean;
  /** Items above Rename, Edit files and Delete. */
  before?: ReactNode;
}) {
  const router = useRouter();
  const me = useMe();
  const [dialog, setDialog] = useState<"rename" | "delete" | null>(null);
  const can = scanAbilities(project, scan, me.data?.id);
  if (!before && !can.rename && !can.edit && !can.remove) return null;
  return (
    <>
      <Menu>
        <MenuTrigger asChild>
          <button
            type="button"
            className={compact ? "icon-btn !size-7" : "icon-btn"}
            aria-label={`Actions for ${scan.label}`}
          >
            <MoreHorizontal aria-hidden size={16} />
          </button>
        </MenuTrigger>
        <MenuContent align="end">
          {before}
          {before && (can.rename || can.edit) ? <MenuSeparator /> : null}
          {can.rename ? (
            <MenuItem
              onSelect={() => {
                setDialog("rename");
              }}
            >
              <Pencil aria-hidden size={14} /> Rename
            </MenuItem>
          ) : null}
          {can.edit ? (
            <MenuItem
              onSelect={() => {
                router.push(`${base}/scans/${scan.id}/files`);
              }}
            >
              <FileCode2 aria-hidden size={14} />{" "}
              {scan.source === "agent" ? "View files" : "Edit files"}
            </MenuItem>
          ) : null}
          {can.remove ? (
            <>
              {can.rename || can.edit ? <MenuSeparator /> : null}
              <MenuItem
                danger
                onSelect={() => {
                  setDialog("delete");
                }}
              >
                <Trash2 aria-hidden size={14} /> Delete
              </MenuItem>
            </>
          ) : null}
        </MenuContent>
      </Menu>
      {dialog === "rename" ? (
        <RenameScanDialog
          projectId={project.id}
          scan={scan}
          onClose={() => {
            setDialog(null);
          }}
        />
      ) : null}
      {dialog === "delete" ? (
        <DeleteScanDialog
          projectId={project.id}
          scan={scan}
          revisions={(scans ?? []).filter((s) => s.parent_id === scan.id)}
          onClose={() => {
            setDialog(null);
          }}
          onDeleted={() => {
            if (window.location.pathname.includes(`/scans/${scan.id}`)) {
              router.push(`${base}/scans`);
            }
          }}
        />
      ) : null}
    </>
  );
}

export function RenameScanDialog({
  projectId,
  scan,
  onClose,
}: {
  projectId: string;
  scan: ScanSummary;
  onClose: () => void;
}) {
  const rename = useRenameScan(projectId);
  const [name, setName] = useState(scan.name ?? "");
  const tooLong = name.trim().length > 200;
  const fallback = `Scan #${String(scan.number)}`;
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title={`Rename ${scan.label}`}
        description={`The name shows in the scan list and the workspace. Leave it empty to go back to ${fallback}.`}
      >
        <form
          noValidate
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (tooLong) return;
            rename.mutate(
              { scanId: scan.id, name: name.trim() || null },
              {
                onSuccess: (saved) => {
                  toast({ title: `Renamed to ${saved.label}`, tone: "ok" });
                  onClose();
                },
              },
            );
          }}
        >
          <Field
            label="Name"
            hint={`Up to 200 characters. Empty shows as ${fallback}.`}
            error={tooLong ? "Use up to 200 characters." : undefined}
          >
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={name}
                autoFocus
                autoComplete="off"
                placeholder={fallback}
                aria-describedby={describedBy}
                aria-invalid={invalid || undefined}
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
          <ErrorNote error={rename.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={tooLong} pending={rename.isPending}>
              Save name
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function DeleteScanDialog({
  projectId,
  scan,
  revisions,
  onClose,
  onDeleted,
}: {
  projectId: string;
  scan: ScanSummary;
  revisions: ScanSummary[];
  onClose: () => void;
  onDeleted?: () => void;
}) {
  const remove = useDeleteScan(projectId);
  return (
    <Dialog
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
    >
      <DialogContent
        title={`Delete ${scan.label}?`}
        description="Its scenarios, stored results and kept upload are deleted for everyone in the project. This cannot be undone."
      >
        <div className="flex flex-col gap-4">
          <ul className="list-disc pl-5 text-control text-ink-2">
            <li>The project&apos;s latest figures then come from the newest scan left.</li>
            {revisions.length ? (
              <li>
                {revisions.map((r) => r.label).join(", ")} {revisions.length === 1 ? "was" : "were"}{" "}
                edited from it and {revisions.length === 1 ? "stays" : "stay"}.
              </li>
            ) : null}
          </ul>
          <ErrorNote error={remove.error} />
          <div className="flex justify-end gap-2 border-t border-line pt-4">
            <Button variant="secondary" onClick={onClose}>
              Keep scan
            </Button>
            <Button
              variant="danger"
              pending={remove.isPending}
              onClick={() => {
                remove.mutate(scan.id, {
                  onSuccess: () => {
                    toast({ title: `Deleted ${scan.label}`, tone: "ok" });
                    onClose();
                    onDeleted?.();
                  },
                });
              }}
            >
              <Trash2 aria-hidden size={14} />
              Delete {scan.label}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
