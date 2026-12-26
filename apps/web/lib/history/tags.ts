import type { Deployment, ScanSummary } from "../api/types";
import { providerLabel } from "../providers";
import { STACK_KIND_LABELS } from "../stack-kinds";

export const SERVICES = {
  eks: "EKS",
  aks: "AKS",
  gke: "GKE",
  self_managed: "a self-managed cluster",
} as const;

/** The managed Kubernetes a deployment runs on, or nothing for other frameworks. */
export function serviceOf(d: Pick<Deployment, "platform">): string | null {
  return d.platform ? SERVICES[d.platform] : null;
}

/** "Kubernetes on GKE", "Bicep on Azure". */
export function frameworkAndPlace(d: Deployment): string {
  const place = serviceOf(d) ?? (d.providers[0] ? providerLabel(d.providers[0]) : null);
  return `${STACK_KIND_LABELS[d.framework]}${place ? ` on ${place}` : ""}`;
}

/** What a scan did to the deployments, by name: a new one, one gone, or another framework. */
export function deploymentNotes(scan: ScanSummary, parent: ScanSummary | undefined): string[] {
  if (!parent || !scan.deployments.length || !parent.deployments.length) return [];
  const before = new Map(parent.deployments.map((d) => [d.name, d]));
  const now = new Set(scan.deployments.map((d) => d.name));
  return [
    ...scan.deployments.flatMap((d) => {
      const was = before.get(d.name);
      if (!was) return [`+ ${d.name}: ${frameworkAndPlace(d)}`];
      return was.framework === d.framework ? [] : [`${d.name}: ${STACK_KIND_LABELS[d.framework]}`];
    }),
    ...parent.deployments.filter((d) => !now.has(d.name)).map((d) => `− ${d.name}`),
  ];
}
