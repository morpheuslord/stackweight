"use client";

import { errorMessage } from "@/lib/api/errors";
import type { OrgRole } from "@/lib/api/types";

export const ROLE_LABEL: Record<OrgRole, string> = {
  owner: "Owner",
  admin: "Admin",
  member: "Member",
};

/** Roles this caller may hand out: only owners make owners. */
export function assignableRoles(canManageOwners: boolean): OrgRole[] {
  return canManageOwners ? ["owner", "admin", "member"] : ["admin", "member"];
}

/** The server's sentence for a failed change, under the control that made it. */
export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="text-caption font-medium text-band-high">
      {errorMessage(error)}
    </p>
  );
}

export const th = "px-4 py-2.5 font-medium";
export const td = "px-4 py-2.5";
