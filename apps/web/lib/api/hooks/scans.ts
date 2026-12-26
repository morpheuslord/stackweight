import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import type { CalcProgress } from "../../progress";
import { api } from "../source";
import type { Scenario, ScenarioInput, Sweep } from "../types";
import { qk } from "./keys";

export function useGraph(scanId: string) {
  return useQuery({
    queryKey: qk.graph(scanId),
    queryFn: () => api.graph(scanId),
    enabled: scanId !== "",
    staleTime: Infinity,
  });
}

export function useScenarios(scanId: string) {
  return useQuery({
    queryKey: qk.scenarios(scanId),
    queryFn: () => api.scenarios(scanId),
    enabled: scanId !== "",
  });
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
  const [progress, track] = useProgressReports();
  const query = useQuery({
    queryKey: qk.evaluation(scanId, scenarioId ?? "", input),
    queryFn: ({ signal }) => {
      if (!scenarioId || !input) throw new Error("No scenario selected");
      return api.evaluate(scanId, scenarioId, input, { onProgress: track(), signal });
    },
    enabled: Boolean(scenarioId && input),
    placeholderData: keepPreviousData,
  });
  return { ...query, progress: query.isFetching ? progress : null };
}

/**
 * The load sweep of a scenario body, asked for separately because it is the slow part: an
 * edit's evaluation answers without it, and the sweep follows when the charts need it.
 */
export function useSweepEvaluation(
  scanId: string,
  scenarioId: string | undefined,
  input: ScenarioInput | undefined,
  enabled: boolean,
) {
  const [progress, track] = useProgressReports();
  const [partial, trackPartial] = useLatestRun<Sweep>();
  const query = useQuery({
    queryKey: qk.sweep(scanId, scenarioId ?? "", input),
    queryFn: ({ signal }) => {
      if (!scenarioId || !input) throw new Error("No scenario selected");
      return api.evaluate(scanId, scenarioId, input, {
        sweep: true,
        onProgress: track(),
        onPartialSweep: trackPartial(),
        signal,
      });
    },
    enabled: enabled && Boolean(scenarioId && input),
    staleTime: 60_000,
  });
  const fetching = query.isFetching;
  return {
    ...query,
    progress: fetching ? progress : null,
    /** The sweep's first, coarse points while the rest are computed. */
    partial: fetching ? partial : null,
  };
}

/**
 * The progress reports of the run that started last. `track()` starts a run and returns
 * its callback; reports from runs started earlier are dropped.
 */
function useProgressReports() {
  return useLatestRun<CalcProgress>();
}

/**
 * The value the run that started last reported. `track()` starts a run, clears the value
 * and returns the run's callback; values from runs started earlier are dropped.
 */
function useLatestRun<T>() {
  const [value, setValue] = useState<T | null>(null);
  const run = useRef(0);
  const track = useCallback(() => {
    run.current += 1;
    const id = run.current;
    setValue(null);
    return (v: T) => {
      if (run.current === id) setValue(v);
    };
  }, []);
  return [value, track] as const;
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
  return useQuery({
    queryKey: qk.unknowns(scanId),
    queryFn: () => api.unknowns(scanId),
    enabled: scanId !== "",
  });
}

/** A bigger class for one resource under the scenario as edited; only fetched when enabled. */
export function useClassSuggestion(
  scanId: string,
  address: string,
  input: ScenarioInput | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: qk.classSuggestion(scanId, address, input),
    queryFn: () => {
      if (!input) throw new Error("No scenario selected");
      return api.suggestClass(scanId, input, address);
    },
    enabled: enabled && Boolean(input),
    // Keep the last answer while an edit recomputes, but never show another resource's.
    placeholderData: (previous, query) => (query?.queryKey[3] === address ? previous : undefined),
    staleTime: 30_000,
  });
}

export function useCatalogOptions(type: string, attribute: string, enabled = true) {
  return useQuery({
    queryKey: qk.catalogOptions(type, attribute),
    queryFn: () => api.catalogOptions(type, attribute),
    enabled,
    staleTime: Infinity,
  });
}

function replaceIn(list: Scenario[] | undefined, saved: Scenario): Scenario[] {
  const rest = (list ?? []).filter((s) => s.id !== saved.id);
  const at = (list ?? []).findIndex((s) => s.id === saved.id);
  if (at < 0) return [...rest, saved];
  return [...rest.slice(0, at), saved, ...rest.slice(at)];
}

/** Creates a scenario with the given content and adds it to the cached list. */
export function useCreateScenario(scanId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, input }: { name: string; input: ScenarioInput }) =>
      api.createScenario(scanId, name, input),
    onSuccess: (created) => {
      client.setQueryData<Scenario[]>(qk.scenarios(scanId), (old) => replaceIn(old, created));
    },
  });
}

/**
 * Saves edits with If-Match. On a conflict the error is a ScenarioConflictError holding the
 * server's copy; the caller decides whether to keep it or save over it.
 */
export function useSaveScenario(scanId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ scenario, input }: { scenario: Scenario; input: ScenarioInput }) =>
      api.saveScenario(scenario, input),
    onSuccess: (saved) => {
      client.setQueryData<Scenario[]>(qk.scenarios(scanId), (old) => replaceIn(old, saved));
    },
  });
}

export function useDeleteScenario(scanId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (scenarioId: string) => api.deleteScenario(scenarioId),
    onSuccess: (_void, scenarioId) => {
      client.setQueryData<Scenario[]>(qk.scenarios(scanId), (old) =>
        (old ?? []).filter((s) => s.id !== scenarioId),
      );
    },
  });
}

/** Puts a saved scenario's server copy into the cached list, for "keep their version". */
export function useAdoptScenario(scanId: string) {
  const client = useQueryClient();
  return (scenario: Scenario) => {
    client.setQueryData<Scenario[]>(qk.scenarios(scanId), (old) => replaceIn(old, scenario));
  };
}

/** Downloads the saved scenario's export through a temporary object URL. */
export function useExportScenario() {
  return useMutation({
    mutationFn: async ({
      scenario,
      format,
    }: {
      scenario: Pick<Scenario, "id" | "name">;
      format: "csv" | "json";
    }) => {
      const blob = await api.exportScenario(scenario.id, format);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${scenario.name.replace(/[^\w.-]+/g, "-").replace(/^-+|-+$/g, "") || "scenario"}.${format}`;
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => {
        URL.revokeObjectURL(url);
      }, 0);
    },
  });
}
