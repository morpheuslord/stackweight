import type { Metadata } from "next";
import { DeploymentsScreen } from "@/components/deployments/DeploymentsScreen";

export const metadata: Metadata = { title: "Deployments" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <DeploymentsScreen org={org} slug={project} />;
}
