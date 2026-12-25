import type { Metadata } from "next";
import { BranchesScreen } from "@/components/history/BranchesScreen";

export const metadata: Metadata = { title: "Branches" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <BranchesScreen org={org} slug={project} />;
}
