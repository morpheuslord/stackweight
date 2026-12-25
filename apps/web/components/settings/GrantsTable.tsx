"use client";

import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { Select } from "@/components/ui/Field";
import { useRemoveGrant, useUpdateGrant } from "@/lib/api/hooks/access";
import type { Grant, ProjectRole } from "@/lib/api/types";
import { shortDate } from "@/lib/format";

const TYPE = { user: "Person", team: "Team", org_role: "Org role" } as const;

export function GrantsTable({ projectId, grants }: { projectId: string; grants: Grant[] }) {
  const update = useUpdateGrant(projectId);
  const remove = useRemoveGrant(projectId);
  return (
    <div className="flex flex-col gap-2">
      <ErrorNote error={update.error ?? remove.error} />
      <div
        className="relative overflow-x-auto"
        tabIndex={0}
        role="region"
        aria-label="Who has access"
      >
        <table className="sw-table compact min-w-[640px]">
          <caption className="sr-only">Who can use this project</caption>
          <thead>
            <tr>
              <th scope="col">Who</th>
              <th scope="col">Type</th>
              <th scope="col">Role</th>
              <th scope="col">Granted</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {grants.map((g) => (
              <tr key={g.id}>
                <th scope="row" className="text-left">
                  {g.label}
                  <span className="block text-caption font-normal text-ink-3">{g.detail}</span>
                </th>
                <td className="text-ink-2">{TYPE[g.subject_type]}</td>
                <td>
                  {g.implicit ? (
                    <span className="text-ink-2">
                      Maintainer <span className="text-ink-3">(implicit)</span>
                    </span>
                  ) : (
                    <Select
                      aria-label={`Role for ${g.label}`}
                      value={g.role}
                      compact
                      className="w-[140px]"
                      onChange={(e) => {
                        update.mutate({ grantId: g.id, role: e.target.value as ProjectRole });
                      }}
                    >
                      <option value="viewer">Viewer</option>
                      <option value="editor">Editor</option>
                      <option value="maintainer">Maintainer</option>
                    </Select>
                  )}
                </td>
                <td className="text-caption text-ink-2">
                  {g.granted_at
                    ? `${shortDate(g.granted_at)} by ${g.granted_by ?? "unknown"}`
                    : "n/a"}
                </td>
                <td className="text-right">
                  {g.implicit ? null : (
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => {
                        remove.mutate(g.id);
                      }}
                      aria-label={`Remove ${g.label}`}
                    >
                      Remove
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
