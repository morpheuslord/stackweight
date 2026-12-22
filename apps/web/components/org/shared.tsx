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

/** Cell classes: the sw-table part sets padding, height and the header band. */
export const th = "";
export const td = "";
