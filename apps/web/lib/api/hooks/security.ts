import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../errors";
import { type Accepted, type Cloud, type NewSignIn, securitySource } from "../security-source";
import { api } from "../source";
import type { Project, ProjectSettings } from "../types";
import { qk } from "./keys";
import { useScans } from "./projects";

const sk = {
  state: (projectId: string) => ["projects", projectId, "security"] as const,
  stateOf: (projectId: string, environment: string) =>
    [...sk.state(projectId), "of", environment] as const,
  signIns: (projectId: string, environment: string) =>
    [...sk.state(projectId), "sign-ins", environment] as const,
  scans: (projectId: string) => [...sk.state(projectId), "scans"] as const,
  map: (scanId: string, reading: string, accepted: Accepted[]) =>
    ["scans", scanId, "security", reading, accepted] as const,
};

export const isActive = (scan: { status: string } | null | undefined): boolean =>
  scan?.status === "waiting" || scan?.status === "running";

/**
 * Where the security map stands for an environment. While a scan goes on it is asked again by
 * itself.
 */
export function useSecurity(projectId: string | undefined, environment = "") {
  return useQuery({
    queryKey: sk.stateOf(projectId ?? "", environment),
    queryFn: () => securitySource.state(projectId ?? "", environment),
    enabled: Boolean(projectId),
    refetchInterval: (q) => {
      const state = q.state.data;
      if (!state?.settings.enabled) return false;
      return isActive(state.scan) ? 3_000 : state.scanner_connected ? 60_000 : 15_000;
    },
  });
}

export function useCloudScans(projectId: string | undefined, newest: string | undefined) {
  return useQuery({
    queryKey: [...sk.scans(projectId ?? ""), newest ?? ""],
    queryFn: () => securitySource.scans(projectId ?? ""),
    enabled: Boolean(projectId && newest),
  });
}

/**
 * The map over one scan of the code. It is worked out anew when the cloud was read anew, and when
 * somebody says of another problem that it stays.
 */
export function useSecurityMap(
  scanId: string | undefined,
  readAt: string | undefined,
  accepted: Accepted[] = [],
) {
  return useQuery({
    queryKey: sk.map(scanId ?? "", readAt ?? "", accepted),
    queryFn: () => securitySource.map(scanId ?? ""),
    enabled: Boolean(scanId && readAt),
    staleTime: Infinity,
    placeholderData: keepPreviousData,
    retry: (n, e) => !(e instanceof ApiError) && n < 2,
  });
}

/** The map over a scan for the diagram; nothing is asked while the project has it off. */
export function useMapOfScan(project: Project | undefined, scanId: string) {
  const on = project?.settings.cloud_security?.enabled === true;
  const scans = useScans(on ? project.id : undefined);
  const environment = scans.data?.find((s) => s.id === scanId)?.environment ?? "";
  const state = useSecurity(on && !scans.isPending ? project.id : undefined, environment);
  const readAt = on ? state.data?.reading?.read_at : undefined;
  const map = useSecurityMap(scanId, readAt, state.data?.settings.accepted);
  return readAt ? (map.data ?? null) : null;
}

/** A change after which the state is read again, also when it was refused. */
function useChange<V, R>(projectId: string, run: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSettled: () => client.invalidateQueries({ queryKey: sk.state(projectId) }),
  });
}

export const useStartCloudScan = (projectId: string) =>
  useChange(projectId, (environment: string) => securitySource.start(projectId, environment));

export const useCancelCloudScan = (projectId: string) =>
  useChange(projectId, (id: string) => securitySource.cancel(projectId, id));

export const useForgetCloud = (projectId: string) =>
  useChange(projectId, (_: null) => securitySource.forget(projectId));

export function useCloudSignIns(projectId: string, environment: string) {
  return useQuery({
    queryKey: sk.signIns(projectId, environment),
    queryFn: () => securitySource.signIns(projectId, environment),
  });
}

export const useSaveSignIn = (projectId: string, environment: string) =>
  useChange(projectId, (signIn: NewSignIn) =>
    securitySource.saveSignIn(projectId, environment, signIn),
  );

export const useForgetSignIn = (projectId: string, environment: string) =>
  useChange(projectId, (cloud: Cloud) =>
    securitySource.forgetSignIn(projectId, environment, cloud),
  );

export function useSecuritySettings(org: string, slug: string, projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (cloud: ProjectSettings["cloud_security"]) =>
      api.updateProjectSettings(projectId, { cloud_security: cloud }),
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: sk.state(projectId) }),
        client.invalidateQueries({ queryKey: qk.project(org, slug) }),
      ]),
  });
}
