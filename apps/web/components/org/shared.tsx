export { ErrorNote } from "@/components/ui/ErrorNote";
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

export const th = "px-4 py-2.5 font-medium";
export const td = "px-4 py-2.5";
