import type { Metadata } from "next";
import { Workspace } from "@/components/workspace/Workspace";

export const metadata: Metadata = { title: "Scan workspace" };

export default async function ScanPage({
  params,
  searchParams,
}: {
  params: Promise<{ org: string; project: string; scan: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { org, project, scan } = await params;
  const { lens, node } = await searchParams;
  return (
    <Workspace
      key={`${String(lens)} ${String(node)}`}
      org={org}
      slug={project}
      scanId={scan}
      lens={typeof lens === "string" ? lens : undefined}
      node={typeof node === "string" ? node : undefined}
    />
  );
}
