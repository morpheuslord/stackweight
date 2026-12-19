import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../source";
import type { Scenario, ScenarioInput } from "../types";
import { qk } from "./keys";

export function useGraph(scanId: string) {
  return useQuery({
    queryKey: qk.graph(scanId),
    queryFn: () => api.graph(scanId),
    staleTime: Infinity,
  });
}

export function useScenarios(scanId: string) {
  return useQuery({ queryKey: qk.scenarios(scanId), queryFn: () => api.scenarios(scanId) });
}

/**
 * Evaluates a scenario body. While a new result computes, the previous one stays as
 * placeholder data and `isPlaceholderData` is true, so the workspace can dim it.
 */
export function useEvaluation(
  scanId: string,
  scenarioId: string | undefined,
  input: ScenarioInput | undefined,
) {
  return useQuery({
    queryKey: qk.evaluation(scanId, scenarioId ?? "", input),
    queryFn: () => {
      if (!scenarioId || !input) throw new Error("No scenario selected");
      return api.evaluate(scanId, scenarioId, input);
    },
    enabled: Boolean(scenarioId && input),
    placeholderData: keepPreviousData,
  });
}

export function useComparison(scanId: string, a: Scenario | undefined, b: Scenario | undefined) {
  return useQuery({
    queryKey: qk.compare(scanId, a?.id ?? "", b?.id ?? "", [a, b]),
    queryFn: () => {
      if (!a || !b) throw new Error("Pick two scenarios to compare");
      return api.compare(scanId, a, b);
    },
    enabled: Boolean(a && b),
    placeholderData: keepPreviousData,
  });
}

export function useUnknowns(scanId: string) {
  return useQuery({ queryKey: qk.unknowns(scanId), queryFn: () => api.unknowns(scanId) });
}

export function useCatalogOptions(type: string, attribute: string, enabled = true) {
  return useQuery({
    queryKey: qk.catalogOptions(type, attribute),
    queryFn: () => api.catalogOptions(type, attribute),
    enabled,
    staleTime: Infinity,
  });
}
