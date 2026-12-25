import type { Metadata } from "next";
import { ResourceScreen } from "@/components/history/ResourceScreen";

export const metadata: Metadata = { title: "Resource" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <ResourceScreen org={org} slug={project} />;
}
