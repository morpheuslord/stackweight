"use client";

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Field, Select } from "@/components/ui/Field";
import { useAddGrant, useDirectory } from "@/lib/api/hooks/access";
import type { ProjectRole } from "@/lib/api/types";

/** Grant a person or team a role on this project. */
export function AddAccess({ projectId }: { projectId: string }) {
  const directory = useDirectory(projectId);
  const add = useAddGrant(projectId);
  const [subject, setSubject] = useState("");
  const [role, setRole] = useState<ProjectRole>("viewer");
  const options = directory.data ?? [];
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (subject)
          add.mutate(
            { subjectId: subject, role },
            {
              onSuccess: () => {
                setSubject("");
              },
            },
          );
      }}
    >
      <Field label="Person or team" className="min-w-[240px] flex-1">
        {({ id }) => (
          <Select
            id={id}
            value={subject}
            onChange={(e) => {
              setSubject(e.target.value);
            }}
          >
            <option value="">
              {options.length ? "Choose a member or team" : "Everyone already has access"}
            </option>
            {options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label} ({o.detail})
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Role" className="w-[140px]">
        {({ id }) => (
          <Select
            id={id}
            value={role}
            onChange={(e) => {
              setRole(e.target.value as ProjectRole);
            }}
          >
            <option value="viewer">Viewer</option>
            <option value="editor">Editor</option>
            <option value="maintainer">Maintainer</option>
          </Select>
        )}
      </Field>
      <Button type="submit" variant="primary" disabled={!subject} pending={add.isPending}>
        Add access
      </Button>
      <div className="w-full">
        <ErrorNote error={add.error} />
      </div>
    </form>
  );
}
