import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { admin, type Provider } from "../admin-source";

export const adminKeys = {
  pricing: ["admin", "pricing"] as const,
  users: ["admin", "users"] as const,
};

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
