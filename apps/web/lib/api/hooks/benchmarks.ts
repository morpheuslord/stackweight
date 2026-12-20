import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { BenchmarkImportInput } from "../../benchmarks/types";
import { benchmarks } from "../benchmarks-source";

export const benchKeys = {
  library: ["benchmarks", "library"] as const,
  project: (projectId: string) => ["projects", projectId, "benchmarks"] as const,
};

export function useBenchmarkLibrary() {
  return useQuery({
    queryKey: benchKeys.library,
    queryFn: () => benchmarks.library(),
    staleTime: 5 * 60_000,
  });
}

export function useProjectBenchmarks(projectId: string | undefined) {
  return useQuery({
    queryKey: benchKeys.project(projectId ?? ""),
    queryFn: () => benchmarks.projectEntries(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function usePreviewImport(projectId: string) {
  return useMutation({
    mutationFn: (input: BenchmarkImportInput) => benchmarks.previewImport(projectId, input),
  });
}

export function useSaveImport(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: BenchmarkImportInput) => benchmarks.saveImport(projectId, input),
    onSuccess: () => client.invalidateQueries({ queryKey: benchKeys.project(projectId) }),
  });
}

export function useRemoveProjectBenchmark(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (entryId: string) => benchmarks.removeProjectEntry(projectId, entryId),
    onSuccess: () => client.invalidateQueries({ queryKey: benchKeys.project(projectId) }),
  });
}
