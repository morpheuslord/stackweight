import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { history, type MergeRequest } from "../history-source";
import type {
  BranchState,
  ChartMetric,
  DeviceAnswer,
  FlowTry,
  LoadVersion,
  SystemSettings,
} from "../types";

/** Everything of a project's history sits under one prefix, so one call refreshes it all. */
export const hk = {
  all: (projectId: string) => ["projects", projectId, "history"] as const,
  rows: (projectId: string, branch: string, events: boolean) =>
    [...hk.all(projectId), "rows", branch, events] as const,
  chart: (projectId: string, metric: string) => [...hk.all(projectId), "chart", metric] as const,
  change: (projectId: string, from: string, to: string, same: boolean) =>
    [...hk.all(projectId), "change", from, to, same] as const,
  code: (projectId: string, from: string, to: string) =>
    [...hk.all(projectId), "code", from, to] as const,
  diagram: (projectId: string, from: string, to: string) =>
    [...hk.all(projectId), "diagram", from, to] as const,
  resource: (projectId: string, address: string, branch: string) =>
    [...hk.all(projectId), "resource", address, branch] as const,
  branches: (projectId: string) => [...hk.all(projectId), "branches"] as const,
  merge: (projectId: string, from: string, into: string, choices: unknown) =>
    [...hk.all(projectId), "merge", from, into, choices] as const,
  deployments: (projectId: string) => [...hk.all(projectId), "deployments"] as const,
  loadVersions: (projectId: string) => [...hk.all(projectId), "load-versions"] as const,
  loadChange: (projectId: string, from: number, to: number) =>
    [...hk.all(projectId), "load-change", from, to] as const,
  flow: (scanId: string, action: string, attempt: FlowTry) =>
    ["scans", scanId, "flow", action, attempt] as const,
};

/** The scan list, the project row and the whole history read the change. */
function refresh(client: QueryClient, projectId: string): void {
  void client.invalidateQueries({ queryKey: ["projects", projectId] });
  void client.invalidateQueries({ queryKey: ["orgs"] });
}

/** A page of 50 rows at a time, newest first; `hasNextPage` while there are older ones. */
export function useHistory(projectId: string | undefined, branch = "", events = true) {
  return useInfiniteQuery({
    queryKey: hk.rows(projectId ?? "", branch, events),
    queryFn: ({ pageParam }) =>
      history.history(projectId ?? "", {
        branch: branch || undefined,
        events,
        cursor: pageParam || undefined,
      }),
    initialPageParam: "",
    getNextPageParam: (last) => last.next,
    enabled: Boolean(projectId),
    placeholderData: keepPreviousData,
    // A scan that is still being read or compared moves on by itself.
    refetchInterval: (q) =>
      q.state.data?.pages[0]?.rows.some(
        (r) =>
          r.kind === "scan" &&
          (r.comparison === "working" || !["done", "failed"].includes(r.scan.status)),
      )
        ? 4000
        : false,
  });
}

export function useHistoryChart(projectId: string | undefined, metric: ChartMetric) {
  return useQuery({
    queryKey: hk.chart(projectId ?? "", metric),
    queryFn: () => history.chart(projectId ?? "", metric),
    enabled: Boolean(projectId),
    placeholderData: keepPreviousData,
  });
}

/** Asks again every second while the server works the change out. */
export function useChange(
  projectId: string | undefined,
  from: string,
  to: string,
  sameInputs: boolean,
) {
  return useQuery({
    queryKey: hk.change(projectId ?? "", from, to, sameInputs),
    queryFn: () => history.change(projectId ?? "", from, to, sameInputs),
    enabled: Boolean(projectId && from && to),
    refetchInterval: (q) => (q.state.data?.state === "pending" ? 1000 : false),
    retry: false,
  });
}

export function useCodeChange(projectId: string | undefined, from: string, to: string) {
  return useQuery({
    queryKey: hk.code(projectId ?? "", from, to),
    queryFn: () => history.code(projectId ?? "", from, to),
    enabled: Boolean(projectId && from && to),
  });
}

export function useDiagramChange(projectId: string | undefined, from: string, to: string) {
  return useQuery({
    queryKey: hk.diagram(projectId ?? "", from, to),
    queryFn: () => history.diagram(projectId ?? "", from, to),
    enabled: Boolean(projectId && from && to),
  });
}

export function useResourceLife(projectId: string | undefined, address: string, branch: string) {
  return useQuery({
    queryKey: hk.resource(projectId ?? "", address, branch),
    queryFn: () => history.resource(projectId ?? "", address, branch || undefined),
    enabled: Boolean(projectId && address),
  });
}

export function useBranches(projectId: string | undefined) {
  return useQuery({
    queryKey: hk.branches(projectId ?? ""),
    queryFn: () => history.branches(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useCreateBranch(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, from }: { name: string; from: string }) =>
      history.createBranch(projectId, name, from),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

export function useUpdateBranch(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...patch }: { id: string; name?: string; state?: BranchState }) =>
      history.updateBranch(id, patch),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

export function useDeleteBranch(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, force }: { id: string; force: boolean }) => history.deleteBranch(id, force),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

/** What a merge would do, without recording it. */
export function useMergePreview(
  projectId: string,
  request: Pick<MergeRequest, "from" | "into" | "choices">,
) {
  return useQuery({
    queryKey: hk.merge(projectId, request.from, request.into, request.choices ?? {}),
    queryFn: () => history.merge(projectId, { ...request, message: "", dryRun: true }),
    enabled: Boolean(request.from && request.into && request.from !== request.into),
    placeholderData: keepPreviousData,
    retry: false,
  });
}

export function useMerge(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (request: MergeRequest) => history.merge(projectId, request),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

/** Sets a tag on a scan, or takes it off with `scan: null`. `live` marks the running one. */
export function useTag(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, scan }: { name: string; scan: string | null }) =>
      scan === null ? history.untag(projectId, name) : history.tag(projectId, name, scan),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

export function useRestore(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ scan, branch, message }: { scan: string; branch: string; message?: string }) =>
      history.restore(projectId, scan, branch, message),
    onSuccess: () => {
      refresh(client, projectId);
    },
  });
}

export function useDeployments(projectId: string | undefined) {
  return useQuery({
    queryKey: hk.deployments(projectId ?? ""),
    queryFn: () => history.deployments(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useSaveDeployments(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ settings, version }: { settings: SystemSettings; version: number }) =>
      history.saveDeployments(projectId, settings, version),
    onSuccess: (saved) => {
      client.setQueryData(hk.deployments(projectId), saved);
      refresh(client, projectId);
    },
  });
}

/** One action through the system, worked out again for every number tried. */
export function useRequestFlow(scanId: string | undefined, action: string, attempt: FlowTry) {
  return useQuery({
    queryKey: hk.flow(scanId ?? "", action, attempt),
    queryFn: () => history.flow(scanId ?? "", action || undefined, attempt),
    enabled: Boolean(scanId),
    placeholderData: keepPreviousData,
  });
}

export function useLoadVersions(projectId: string | undefined) {
  return useQuery({
    queryKey: hk.loadVersions(projectId ?? ""),
    queryFn: () => history.loadVersions(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useLoadChange(projectId: string | undefined, from: number, to: number) {
  return useQuery({
    queryKey: hk.loadChange(projectId ?? "", from, to),
    queryFn: () => history.loadChange(projectId ?? "", from, to),
    enabled: Boolean(projectId) && from > 0 && to > 0 && from !== to,
  });
}

export function useRestoreLoad(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (version: LoadVersion) => history.restoreLoad(version),
    onSuccess: () => {
      refresh(client, projectId);
      void client.invalidateQueries({ queryKey: ["projects", projectId, "definitions"] });
    },
  });
}

/** Looks up the terminal waiting behind a short code. */
export function useDevice() {
  return useMutation({ mutationFn: (code: string) => history.device(code) });
}

export function useAnswerDevice() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (answer: DeviceAnswer) => history.answerDevice(answer),
    onSuccess: () => client.invalidateQueries({ queryKey: ["terminals"] }),
  });
}

export function useTerminals() {
  return useQuery({ queryKey: ["terminals"], queryFn: () => history.terminals() });
}

export function useDisconnect() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => history.disconnect(id),
    onSuccess: () => client.invalidateQueries({ queryKey: ["terminals"] }),
  });
}
