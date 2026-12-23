import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ai, type AiModelProvider, type AiSettingsChange, type ExplainRequest } from "../ai-source";

export const aiKeys = {
  settings: ["admin", "ai"] as const,
  status: (scanId: string) => ["ai-status", scanId] as const,
};

export function useAiSettings(enabled = true) {
  return useQuery({ queryKey: aiKeys.settings, queryFn: () => ai.settings(), enabled });
}

export function useSaveAiSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (change: AiSettingsChange) => ai.saveSettings(change),
    onSuccess: (saved) => {
      client.setQueryData(aiKeys.settings, saved);
      void client.invalidateQueries({ queryKey: ["ai-status"] });
    },
  });
}

export function useAiModels() {
  return useMutation({
    mutationFn: ({
      provider,
      apiKey,
      baseUrl,
    }: {
      provider: AiModelProvider;
      apiKey?: string;
      baseUrl?: string;
    }) => ai.models(provider, apiKey, baseUrl),
  });
}

export function useAiTest() {
  return useMutation({ mutationFn: () => ai.test() });
}

export function useAiStatus(scanId: string) {
  return useQuery({
    queryKey: aiKeys.status(scanId),
    queryFn: () => ai.status(scanId),
    staleTime: 60_000,
  });
}

export function useExplainPreview(scanId: string) {
  return useMutation({ mutationFn: (request: ExplainRequest) => ai.preview(scanId, request) });
}

export function useExplain(scanId: string) {
  return useMutation({ mutationFn: (request: ExplainRequest) => ai.explain(scanId, request) });
}
