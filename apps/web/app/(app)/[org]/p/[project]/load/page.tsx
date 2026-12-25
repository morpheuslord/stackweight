import type { Metadata } from "next";
import { FlowScreen } from "@/components/load/FlowScreen";

export const metadata: Metadata = { title: "Request flow" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <FlowScreen org={org} slug={project} />;
}
