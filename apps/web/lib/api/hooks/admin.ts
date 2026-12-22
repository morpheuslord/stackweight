import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { admin, type InstanceUserUpdate, type Provider } from "../admin-source";

export const adminKeys = {
  pricing: ["admin", "pricing"] as const,
  users: ["admin", "users"] as const,
  orgs: ["admin", "orgs"] as const,
  mail: ["admin", "mail"] as const,
  audit: (prefix: string, beforeId: string | undefined) =>
    ["admin", "audit", prefix, beforeId ?? ""] as const,
};

export function useInstanceAudit(prefix: string, beforeId: string | undefined, limit: number) {
  return useQuery({
    queryKey: adminKeys.audit(prefix, beforeId),
    queryFn: () =>
      admin.audit({
        limit,
        ...(prefix ? { action_prefix: prefix } : {}),
        ...(beforeId ? { before_id: beforeId } : {}),
      }),
  });
}

export function useMailStatus(enabled = true) {
  return useQuery({ queryKey: adminKeys.mail, queryFn: () => admin.mailStatus(), enabled });
}

export function useSendTestMail() {
  return useMutation({ mutationFn: (to?: string) => admin.sendTestMail(to) });
}

export function usePricingStatus(enabled = true) {
  return useQuery({ queryKey: adminKeys.pricing, queryFn: () => admin.pricingStatus(), enabled });
}

export function useRefreshPricing() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ providers, force }: { providers: Provider[]; force: boolean }) =>
      admin.refreshPricing(providers, force),
    onSuccess: () => client.invalidateQueries({ queryKey: adminKeys.pricing }),
  });
}

export function useImportPricing() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ file, force }: { file: Blob; force: boolean }) =>
      admin.importPricing(file, force),
    onSuccess: () => client.invalidateQueries({ queryKey: adminKeys.pricing }),
  });
}

export function useInstanceUsers(enabled = true) {
  return useQuery({ queryKey: adminKeys.users, queryFn: () => admin.users(), enabled });
}

export function useUpdateInstanceUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, change }: { id: string; change: InstanceUserUpdate }) =>
      admin.updateUser(id, change),
    onSuccess: () => client.invalidateQueries({ queryKey: adminKeys.users }),
  });
}

export function useInstanceOrgs(enabled = true) {
  return useQuery({ queryKey: adminKeys.orgs, queryFn: () => admin.orgs(), enabled });
}
