import type { Metadata } from "next";
import { Workspace } from "@/components/workspace/Workspace";

export const metadata: Metadata = { title: "Scan workspace" };

export default async function ScanPage({
  params,
}: {
  params: Promise<{ org: string; project: string; scan: string }>;
}) {
  const { org, project, scan } = await params;
  return <Workspace org={org} slug={project} scanId={scan} />;
}
