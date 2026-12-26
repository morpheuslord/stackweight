import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  alertsSource,
  type ChannelInput,
  type ChannelPatch,
  type RuleInput,
  type RulePatch,
} from "../alerts-source";

const ak = {
  all: (projectId: string) => ["projects", projectId, "alerts"] as const,
  history: (projectId: string) => [...ak.all(projectId), "history"] as const,
};

export function useAlerts(projectId: string | undefined) {
  return useQuery({
    queryKey: ak.all(projectId ?? ""),
    queryFn: () => alertsSource.alerts(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useAlertHistory(projectId: string | undefined) {
  return useInfiniteQuery({
    queryKey: ak.history(projectId ?? ""),
    queryFn: ({ pageParam }) => alertsSource.history(projectId ?? "", pageParam || undefined),
    initialPageParam: "",
    getNextPageParam: (last) => last.next,
    enabled: Boolean(projectId),
    // A message on its way arrives by itself.
    refetchInterval: (q) =>
      q.state.data?.pages[0]?.alerts.some((a) => a.deliveries?.some((d) => d.status === "pending"))
        ? 10_000
        : false,
  });
}

/** A change that the lists read again once it is made. */
function useChange<V, R>(projectId: string, run: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSettled: () => client.invalidateQueries({ queryKey: ak.all(projectId) }),
  });
}

export const useSaveRule = (projectId: string) =>
  useChange(projectId, ({ id, input }: { id: string | null; input: RuleInput }) =>
    id
      ? alertsSource.changeRule(id, { amount: input.amount, percent: input.percent })
      : alertsSource.addRule(projectId, input),
  );

export const usePatchRule = (projectId: string) =>
  useChange(projectId, ({ id, patch }: { id: string; patch: RulePatch }) =>
    alertsSource.changeRule(id, patch),
  );

export const useDeleteRule = (projectId: string) =>
  useChange(projectId, (id: string) => alertsSource.deleteRule(id));

export const useAddChannel = (projectId: string) =>
  useChange(projectId, (input: ChannelInput) => alertsSource.addChannel(projectId, input));

export const usePatchChannel = (projectId: string) =>
  useChange(projectId, ({ id, patch }: { id: string; patch: ChannelPatch }) =>
    alertsSource.changeChannel(id, patch),
  );

export const useDeleteChannel = (projectId: string) =>
  useChange(projectId, (id: string) => alertsSource.deleteChannel(id));

export const useTestChannel = (projectId: string) =>
  useChange(projectId, (id: string) => alertsSource.test(id));
