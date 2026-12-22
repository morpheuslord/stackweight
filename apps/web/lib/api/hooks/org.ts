import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../source";
import type { AuditFilter, OrgRole, OrgUpdate } from "../types";
import { qk } from "./keys";

export function useOrgs() {
  return useQuery({ queryKey: qk.orgs, queryFn: () => api.orgs() });
}

/** One organisation by its URL slug, with the caller's permissions in it. */
export function useOrg(slug: string) {
  return useQuery({ queryKey: qk.org(slug), queryFn: () => api.org(slug) });
}

export function useCreateOrg() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, slug }: { name: string; slug: string }) => api.createOrg(name, slug),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: qk.orgs }),
        client.invalidateQueries({ queryKey: qk.me }),
      ]),
  });
}

export function useUpdateOrg(orgId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (patch: OrgUpdate) => api.updateOrg(orgId, patch),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: qk.orgs }),
        client.invalidateQueries({ queryKey: qk.me }),
      ]),
  });
}

function on(orgId: string | undefined) {
  return { enabled: Boolean(orgId), id: orgId ?? "" };
}

export function useMembers(orgId: string | undefined) {
  const { enabled, id } = on(orgId);
  return useQuery({ queryKey: qk.members(id), queryFn: () => api.members(id), enabled });
}

export function useInvites(orgId: string | undefined) {
  const { enabled, id } = on(orgId);
  return useQuery({ queryKey: qk.invites(id), queryFn: () => api.invites(id), enabled });
}

export function useTeams(orgId: string | undefined) {
  const { enabled, id } = on(orgId);
  return useQuery({ queryKey: qk.teams(id), queryFn: () => api.teams(id), enabled });
}

export function useOrgAudit(orgId: string | undefined, filter: AuditFilter) {
  const { enabled, id } = on(orgId);
  return useQuery({
    queryKey: qk.orgAudit(id, filter),
    queryFn: () => api.orgAudit(id, filter),
    enabled,
  });
}

/** Mutations that change members, invites or teams refresh the lists they touch. */
function useOrgMutation<A, R>(orgId: string, fn: (args: A) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => client.invalidateQueries({ queryKey: ["org-admin", orgId] }),
  });
}

export const useAddMember = (orgId: string) =>
  useOrgMutation(orgId, ({ email, role }: { email: string; role: OrgRole }) =>
    api.addMember(orgId, email, role),
  );

export const useChangeMemberRole = (orgId: string) =>
  useOrgMutation(orgId, ({ userId, role }: { userId: string; role: OrgRole }) =>
    api.changeMemberRole(orgId, userId, role),
  );

export const useRemoveMember = (orgId: string) =>
  useOrgMutation(orgId, (userId: string) => api.removeMember(orgId, userId));

export const useCreateInvite = (orgId: string) =>
  useOrgMutation(orgId, ({ email, role }: { email: string; role: OrgRole }) =>
    api.createInvite(orgId, email, role),
  );

export const useWithdrawInvite = (orgId: string) =>
  useOrgMutation(orgId, (inviteId: string) => api.withdrawInvite(orgId, inviteId));

export const useResendInvite = (orgId: string) =>
  useOrgMutation(orgId, (inviteId: string) => api.resendInvite(orgId, inviteId));

export function useOrgAuditActions(orgId: string | undefined) {
  const { enabled, id } = on(orgId);
  return useQuery({
    queryKey: ["org-admin", id, "audit-actions"],
    queryFn: () => api.orgAuditActions(id),
    enabled,
    staleTime: 60_000,
  });
}

export const useCreateTeam = (orgId: string) =>
  useOrgMutation(orgId, (name: string) => api.createTeam(orgId, name));

export const useRenameTeam = (orgId: string) =>
  useOrgMutation(orgId, ({ teamId, name }: { teamId: string; name: string }) =>
    api.renameTeam(teamId, name),
  );

export const useDeleteTeam = (orgId: string) =>
  useOrgMutation(orgId, (teamId: string) => api.deleteTeam(teamId));

export const useAddTeamMember = (orgId: string) =>
  useOrgMutation(orgId, ({ teamId, userId }: { teamId: string; userId: string }) =>
    api.addTeamMember(teamId, userId),
  );

export const useRemoveTeamMember = (orgId: string) =>
  useOrgMutation(orgId, ({ teamId, userId }: { teamId: string; userId: string }) =>
    api.removeTeamMember(teamId, userId),
  );
