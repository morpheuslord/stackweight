import type { Metadata } from "next";
import { LoadVersionsScreen } from "@/components/load/LoadVersionsScreen";

export const metadata: Metadata = { title: "Load versions" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <LoadVersionsScreen org={org} slug={project} />;
}
