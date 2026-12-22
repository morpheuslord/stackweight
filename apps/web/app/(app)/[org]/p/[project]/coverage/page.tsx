import type { Metadata } from "next";
import { CoverageScreen } from "@/components/coverage/CoverageScreen";

export const metadata: Metadata = { title: "Coverage" };

export default async function CoveragePage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <CoverageScreen org={org} slug={project} />;
}
