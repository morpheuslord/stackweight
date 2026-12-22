import type { Metadata } from "next";
import { ScansScreen } from "@/components/project/ScansScreen";

export const metadata: Metadata = { title: "Scans" };

export default async function ScansPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <ScansScreen org={org} slug={project} />;
}
