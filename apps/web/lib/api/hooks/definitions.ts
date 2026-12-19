import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../source";
import { qk } from "./keys";

export function useDefinitionSet(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.definitionSet(projectId ?? ""),
    queryFn: () => api.definitionSet(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

/** Validates the script. Pass an already debounced string (400 ms in the editor). */
export function useDefinitionDiagnostics(yaml: string | undefined) {
  return useQuery({
    queryKey: qk.validate(yaml ?? ""),
    queryFn: () => api.validateDefinitions(yaml ?? ""),
    enabled: yaml !== undefined,
    placeholderData: keepPreviousData,
  });
}
