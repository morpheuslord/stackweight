import type { Metadata } from "next";
import { ScanFilesScreen } from "@/components/scans/ScanFilesScreen";

export const metadata: Metadata = { title: "Scan files" };

export default async function ScanFilesPage({
  params,
}: {
  params: Promise<{ org: string; project: string; scan: string }>;
}) {
  const { org, project, scan } = await params;
  return <ScanFilesScreen org={org} slug={project} scanId={scan} />;
}
