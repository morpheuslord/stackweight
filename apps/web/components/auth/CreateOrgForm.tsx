"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { errorMessage } from "@/lib/api/errors";
import { useCreateOrg } from "@/lib/api/hooks/org";
import { SLUG_HINT, SLUG_PATTERN, slugify } from "@/lib/slug";

/** Name and slug for a new organisation; the slug follows the name until edited. */
export function CreateOrgForm({ onCreated }: { onCreated: (slug: string) => void }) {
  const create = useCreateOrg();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [error, setError] = useState<{ name?: string; slug?: string }>({});
  const effectiveSlug = slugEdited ? slug : slugify(name);

  return (
    <form
      noValidate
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
            onSuccess: (org) => {
              onCreated(org.slug);
            },
            onError: (err) => {
              setError({ slug: errorMessage(err) });
            },
          },
        );
      }}
    >
      <Field label="Organisation name" error={error.name}>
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
        hint={`Used in links: /${effectiveSlug || "slug"}/projects`}
        error={error.slug}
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
              setSlugEdited(true);
              setError({});
            }}
          />
        )}
      </Field>
      <Button
        type="submit"
        variant="primary"
        size="lg"
        pending={create.isPending}
        className="w-full"
      >
        Create organisation
      </Button>
    </form>
  );
}
