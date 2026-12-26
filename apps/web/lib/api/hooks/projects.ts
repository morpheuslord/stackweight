import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type UploadPlace } from "../source";
import type { ProjectSettings, ScanRevision, UploadProgress } from "../types";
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
    mutationFn: ({
      file,
      onProgress,
      place,
    }: {
      file: File;
      onProgress: (p: UploadProgress) => void;
      place?: UploadPlace;
    }) => api.upload(projectId, file, onProgress, place),
    onSettled: () => {
      // Prefix match: the scan list and every part of the history.
      void client.invalidateQueries({ queryKey: ["projects", projectId] });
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

/** Renames a scan; the scan list and the projects' latest-scan rows read the new name. */
export function useRenameScan(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ scanId, name }: { scanId: string; name: string | null }) =>
      api.renameScan(scanId, name),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["projects", projectId] });
      void client.invalidateQueries({ queryKey: ["orgs"] });
    },
  });
}

/**
 * Deletes a scan. The project's latest and baseline figures come from the scans left, so the
 * project rows are read again too.
 */
export function useDeleteScan(projectId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (scanId: string) => api.deleteScan(scanId),
    onSuccess: (_done, scanId) => {
      client.removeQueries({ queryKey: ["scans", scanId] });
      void client.invalidateQueries({ queryKey: ["projects", projectId] });
      void client.invalidateQueries({ queryKey: ["orgs"] });
    },
  });
}

/** The environments a scan's code has values for; they never change. */
export function useScanEnvironments(scanId: string) {
  return useQuery({
    queryKey: qk.scanEnvironments(scanId),
    queryFn: () => api.scanEnvironments(scanId),
    staleTime: Infinity,
  });
}

/** The environments a chosen zip can be read for. The scan can go on without the answer. */
export function useUploadEnvironments(projectId: string, file: File | null) {
  return useQuery({
    queryKey: [
      "upload-environments",
      projectId,
      file?.name ?? "",
      file?.size ?? 0,
      file?.lastModified ?? 0,
    ],
    queryFn: () => (file ? api.uploadEnvironments(projectId, file) : []),
    enabled: file !== null,
    retry: false,
    staleTime: Infinity,
  });
}

export function useScanFiles(scanId: string) {
  return useQuery({ queryKey: qk.scanFiles(scanId), queryFn: () => api.scanFiles(scanId) });
}

/** One file's text; it does not change, so it is read once. */
export function useScanFile(scanId: string, path: string | null) {
  return useQuery({
    queryKey: qk.scanFile(scanId, path ?? ""),
    queryFn: () => api.scanFile(scanId, path ?? ""),
    enabled: path !== null,
    staleTime: Infinity,
  });
}

/** Saves edited files as a new scan, which is parsed and evaluated like an upload. */
export function useReviseScan(projectId: string, scanId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (revision: ScanRevision) => api.reviseScan(scanId, revision),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["projects", projectId] });
      void client.invalidateQueries({ queryKey: ["orgs"] });
    },
  });
}
