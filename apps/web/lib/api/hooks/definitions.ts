import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../source";
import { qk } from "./keys";

export function useDefinitionSet(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.definitionSet(projectId ?? ""),
    queryFn: () => api.definitionSet(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

/**
 * Validates the script against the scan's resources. Pass an already debounced string
 * (400 ms in the editor).
 */
export function useDefinitionDiagnostics(yaml: string | undefined, scanId?: string) {
  return useQuery({
    queryKey: qk.validate(yaml ?? "", scanId ?? ""),
    queryFn: () => api.validateDefinitions(yaml ?? "", scanId),
    enabled: yaml !== undefined,
    placeholderData: keepPreviousData,
  });
}

export function useSaveDefinitions(projectId: string, setId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (saved: string | { yaml: string; message?: string }) =>
      typeof saved === "string"
        ? api.saveDefinitions(projectId, setId, saved)
        : api.saveDefinitions(projectId, setId, saved.yaml, saved.message),
    onSuccess: (saved) => {
      client.setQueryData(qk.definitionSet(projectId), saved);
      void client.invalidateQueries({ queryKey: ["projects", projectId, "history"] });
      // Definitions can name outside services, which the scans' diagrams then draw.
      void client.invalidateQueries({ queryKey: ["scans"] });
    },
  });
}
