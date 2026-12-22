import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../source";
import type { ProjectSettings, UploadProgress } from "../types";
import { qk } from "./keys";

export function useProjects(org: string) {
  return useQuery({ queryKey: qk.projects(org), queryFn: () => api.projects(org) });
}

export function useProject(org: string, slug: string) {
  return useQuery({
    queryKey: qk.project(org, slug),
    queryFn: () => api.project(org, slug),
    enabled: org !== "" && slug !== "",
  });
}

export function useScans(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.scans(projectId ?? ""),
    queryFn: () => api.scans(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useUploadProgress(projectId: string | undefined) {
  return useQuery({
    queryKey: qk.upload(projectId ?? ""),
    queryFn: () => api.uploadProgress(projectId ?? ""),
    enabled: Boolean(projectId),
  });
}

export function useUpload(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ file, onProgress }: { file: File; onProgress: (p: UploadProgress) => void }) =>
      api.upload(projectId, file, onProgress),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: qk.scans(projectId) });
      void client.invalidateQueries({ queryKey: ["orgs"] });
    },
  });
}

export function useCreateProject(orgSlug: string, orgId: string | undefined) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ name, slug }: { name: string; slug: string }) =>
      api.createProject(orgId ?? "", name, slug),
    onSuccess: () => client.invalidateQueries({ queryKey: qk.projects(orgSlug) }),
  });
}

export function useUpdateProjectSettings(orgSlug: string, projectSlug: string, projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (settings: Partial<ProjectSettings>) =>
      api.updateProjectSettings(projectId, settings),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: qk.project(orgSlug, projectSlug) });
      void client.invalidateQueries({ queryKey: qk.projects(orgSlug) });
    },
  });
}

export function useRenameProject(orgSlug: string, projectSlug: string, projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => api.renameProject(projectId, name),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: qk.project(orgSlug, projectSlug) });
      void client.invalidateQueries({ queryKey: qk.projects(orgSlug) });
    },
  });
}

/** Deletes the project; the caller moves away from its pages on success. */
export function useDeleteProject(orgSlug: string, projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.deleteProject(projectId),
    onSuccess: () => {
      client.removeQueries({ queryKey: ["projects", projectId] });
      void client.invalidateQueries({ queryKey: qk.projects(orgSlug) });
    },
  });
}
