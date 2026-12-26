import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../source";
import type { AgentKeyScope, ProjectRole } from "../types";
import { qk } from "./keys";

export function useGrants(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.grants(projectId ?? ""),
    queryFn: () => api.grants(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useDirectory(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.directory(projectId ?? ""),
    queryFn: () => api.directory(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useAddGrant(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ subjectId, role }: { subjectId: string; role: ProjectRole }) =>
      api.addGrant(projectId, subjectId, role),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: qk.grants(projectId) }),
        client.invalidateQueries({ queryKey: qk.directory(projectId) }),
      ]),
  });
}

export function useAgentKeys(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.agentKeys(projectId ?? ""),
    queryFn: () => api.agentKeys(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useCreateAgentKey(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      days,
      scopes,
    }: {
      name: string;
      days?: number;
      scopes?: AgentKeyScope[];
    }) => api.createAgentKey(projectId, name, days, scopes),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.agentKeys(projectId) }),
  });
}

export function useRevokeAgentKey(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (keyId: string) => api.revokeAgentKey(projectId, keyId),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.agentKeys(projectId) }),
  });
}

/** Takes the right to change projects from a person's terminal. */
export function useStopChanges(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (keyId: string) => api.stopAgentChanges(projectId, keyId),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.agentKeys(projectId) }),
  });
}

export function useAudit(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.audit(projectId ?? ""),
    queryFn: () => api.audit(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useUpdateGrant(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ grantId, role }: { grantId: string; role: ProjectRole }) =>
      api.updateGrant(projectId, grantId, role),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.grants(projectId) }),
  });
}

export function useRemoveGrant(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (grantId: string) => api.removeGrant(projectId, grantId),
    onSuccess: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: qk.grants(projectId) }),
        client.invalidateQueries({ queryKey: qk.directory(projectId) }),
      ]),
  });
}
