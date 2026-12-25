import type { Metadata } from "next";
import { AgentScreen } from "@/components/agent/AgentScreen";

export const metadata: Metadata = { title: "Agent" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <AgentScreen org={org} slug={project} />;
}
