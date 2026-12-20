"use client";

import { Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { errorMessage } from "@/lib/api/errors";
import { useCreateProject } from "@/lib/api/hooks/projects";
import { SLUG_HINT, SLUG_PATTERN, slugify } from "@/lib/slug";

/** A "New project" button that opens a name and slug form; the slug follows the name. */
export function NewProject({ org, orgId }: { org: string; orgId: string }) {
  const router = useRouter();
  const create = useCreateProject(org, orgId);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState<string | null>(null);
  const [error, setError] = useState<{ name?: string; slug?: string }>({});
  const effectiveSlug = slug ?? slugify(name);

  if (!open) {
    return (
      <Button
        variant="primary"
        onClick={() => {
          setOpen(true);
        }}
      >
        <Plus aria-hidden size={15} />
        New project
      </Button>
    );
  }
  return (
    <form
      noValidate
      aria-label="New project"
      className="flex w-full flex-wrap items-start gap-2 rounded-panel border border-line bg-surface p-4"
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
      <Field label="Project name" error={error.name} className="min-w-[220px] flex-1">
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
      <Field
        label="Slug"
        hint={`/${org}/p/${effectiveSlug || "slug"}`}
        error={error.slug}
        className="min-w-[220px] flex-1"
      >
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
      <div className="flex gap-2 pt-[26px]">
        <Button type="submit" variant="primary" pending={create.isPending}>
          Create project
        </Button>
        <Button
          variant="ghost"
          onClick={() => {
            setOpen(false);
            setError({});
          }}
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}
