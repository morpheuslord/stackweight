"use client";

import { Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { errorMessage } from "@/lib/api/errors";
import { useCreateProject } from "@/lib/api/hooks/projects";
import { SLUG_HINT, SLUG_PATTERN, slugify } from "@/lib/slug";

/** A "New project" button that opens a dialog with a name and slug; the slug follows the name. */
export function NewProject({ org, orgId }: { org: string; orgId: string }) {
  const router = useRouter();
  const create = useCreateProject(org, orgId);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState<string | null>(null);
  const [error, setError] = useState<{ name?: string; slug?: string }>({});
  const effectiveSlug = slug ?? slugify(name);

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) setError({});
      }}
    >
      <DialogTrigger asChild>
        <Button variant="primary">
          <Plus aria-hidden size={15} />
          New project
        </Button>
      </DialogTrigger>
      <DialogContent
        title="New project"
        description="A project holds the scans of one stack, its definitions and who can see it."
        width={460}
      >
        <form
          noValidate
          aria-label="New project"
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (!name.trim()) {
              setError({ name: "Enter a name." });
              return;
            }
            if (!SLUG_PATTERN.test(effectiveSlug)) {
              setError({ slug: SLUG_HINT });
              return;
            }
            create.mutate(
              { name: name.trim(), slug: effectiveSlug },
              {
                onSuccess: (project) => {
                  router.push(`/${org}/p/${project.slug}`);
                },
                onError: (err) => {
                  setError({ slug: errorMessage(err) });
                },
              },
            );
          }}
        >
          <Field label="Project name" error={error.name}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={name}
                autoFocus
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setName(e.target.value);
                  setError({});
                }}
              />
            )}
          </Field>
          <Field label="Slug" hint={`/${org}/p/${effectiveSlug || "slug"}`} error={error.slug}>
            {({ id, describedBy, invalid }) => (
              <Input
                id={id}
                value={effectiveSlug}
                spellCheck={false}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                onChange={(e) => {
                  setSlug(e.target.value);
                  setError({});
                }}
              />
            )}
          </Field>
          <div className="flex justify-end gap-2 pt-1">
            <Button
              variant="ghost"
              onClick={() => {
                setOpen(false);
                setError({});
              }}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" pending={create.isPending}>
              Create project
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
