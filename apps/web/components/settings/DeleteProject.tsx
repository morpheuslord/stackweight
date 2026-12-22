"use client";

import { Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Input } from "@/components/ui/Field";
import { useDeleteProject, useScans } from "@/lib/api/hooks/projects";
import type { Project } from "@/lib/api/types";

/** "dating-app and its 6 scans", or just the slug before the scans load or when there are none. */
export function deleteSubject(slug: string, scans: number | undefined): string {
  if (!scans) return slug;
  return `${slug} and its ${String(scans)} scan${scans === 1 ? "" : "s"}`;
}

/**
 * The danger zone: deletes the project after its slug is typed. Shown only to callers who
 * hold `project.delete` (maintainers, organisation owners and admins); the server checks too.
 */
export function DeleteProject({ org, project }: { org: string; project: Project }) {
  const router = useRouter();
  const scans = useScans(project.id);
  const remove = useDeleteProject(org, project.id);
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  if (!project.my_permissions.includes("project.delete")) return null;
  const subject = deleteSubject(project.slug, scans.data?.length);
  const matches = typed.trim() === project.slug;
  return (
    <section
      aria-labelledby="delete-project-heading"
      className="sheet mt-5 max-w-[860px] overflow-hidden border-error/60"
      data-settle
    >
      <h2
        id="delete-project-heading"
        className="border-b border-line px-[18px] py-3.5 text-h3 font-semibold text-error"
      >
        Delete project
      </h2>
      <div className="flex flex-wrap items-center gap-4 px-[18px] py-4">
        <div className="min-w-[240px] flex-1">
          <p className="font-medium text-ink">Delete {subject}</p>
          <p className="max-w-[60ch] text-caption text-ink-3">
            Scenarios, definitions, benchmarks, kept uploads, access and agent keys go too. This
            cannot be undone.
          </p>
        </div>
        <Dialog
          open={open}
          onOpenChange={(o) => {
            setOpen(o);
            if (!o) {
              setTyped("");
              remove.reset();
            }
          }}
        >
          <DialogTrigger asChild>
            <Button variant="danger">
              <Trash2 aria-hidden size={14} />
              Delete project
            </Button>
          </DialogTrigger>
          <DialogContent
            title={`Delete ${project.slug}?`}
            description={`This deletes ${subject} for everyone in ${org}, with its scenarios, definitions, kept uploads and agent keys. Agents using its keys stop working at once.`}
          >
            <form
              noValidate
              className="flex flex-col gap-4"
              onSubmit={(e) => {
                e.preventDefault();
                if (!matches) return;
                remove.mutate(undefined, {
                  onSuccess: () => {
                    setOpen(false);
                    router.push(`/${org}/projects`);
                  },
                });
              }}
            >
              <Field
                label={
                  <>
                    Type <span className="font-mono">{project.slug}</span> to confirm
                  </>
                }
              >
                {({ id, describedBy }) => (
                  <Input
                    id={id}
                    value={typed}
                    autoFocus
                    autoComplete="off"
                    spellCheck={false}
                    aria-describedby={describedBy}
                    onChange={(e) => {
                      setTyped(e.target.value);
                    }}
                  />
                )}
              </Field>
              <ErrorNote error={remove.error} />
              <div className="flex justify-end gap-2 border-t border-line pt-4">
                <Button
                  variant="secondary"
                  onClick={() => {
                    setOpen(false);
                  }}
                >
                  Keep project
                </Button>
                <Button
                  type="submit"
                  variant="danger"
                  disabled={!matches}
                  pending={remove.isPending}
                >
                  <Trash2 aria-hidden size={14} />
                  Delete {project.slug}
                </Button>
              </div>
            </form>
          </DialogContent>
        </Dialog>
      </div>
    </section>
  );
}
