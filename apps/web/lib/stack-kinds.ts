import type { StackKind } from "@/lib/api/types";

/** The name people see for each infrastructure format. */
export const STACK_KIND_LABELS: Record<StackKind, string> = {
  terraform: "Terraform",
  ansible: "Ansible",
  cloudformation: "CloudFormation",
  cdk: "CDK",
  arm: "Azure ARM",
  bicep: "Bicep",
  kubernetes: "Kubernetes",
  mixed: "Several formats",
};
