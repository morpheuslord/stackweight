import type { FoundEnvironment, ScanEnvironments } from "../api/types";

/** What the dating app's code has besides its own values: one file for each environment. */
const FOUND: ScanEnvironments = {
  environment: null,
  environments: [
    {
      name: "prod",
      files: ["prod.tfvars"],
      deployment: null,
      status: "unused",
      setting: null,
      unread: null,
      sets: [
        {
          address: "aws_instance.api",
          attribute: "count",
          value: "6",
          now: "3",
          scales: null,
        },
      ],
    },
    {
      name: "staging",
      files: ["staging.tfvars"],
      deployment: null,
      status: "unused",
      setting: null,
      unread: null,
      sets: [],
    },
  ],
};

/** The shop that scales is read for staging; its values for production are not in use. */
const SHOP: ScanEnvironments = {
  environment: null,
  environments: [
    {
      name: "prod",
      files: ["prod.tfvars"],
      deployment: null,
      status: "unused",
      setting: null,
      unread: null,
      sets: [
        {
          address: "aws_autoscaling_group.api",
          attribute: "min_size",
          value: "4",
          now: "2",
          scales: null,
        },
        {
          address: "aws_autoscaling_group.api",
          attribute: "max_size",
          value: "12",
          now: "8",
          scales: null,
        },
      ],
    },
  ],
};

/** An upload and a scan from a terminal have values for two environments; the others have none. */
export function mockEnvironmentsOf(scanId: string): ScanEnvironments {
  if (scanId === "scan_scaling-shop") return structuredClone(SHOP);
  return scanId === "scan_14" || scanId === "scan_12"
    ? structuredClone(FOUND)
    : { environment: null, environments: [] };
}

/** The .tfvars files a zip lists, as the server would find them. */
export async function environmentsInZip(file: File): Promise<FoundEnvironment[]> {
  const text = new TextDecoder("latin1").decode(await file.arrayBuffer());
  const names = new Set<string>();
  for (const m of text.matchAll(/([\w-]+)\.tfvars/g)) if (m[1]) names.add(m[1]);
  names.delete("terraform");
  return [...names].map((name) => ({ name, files: [`${name}.tfvars`] }));
}
