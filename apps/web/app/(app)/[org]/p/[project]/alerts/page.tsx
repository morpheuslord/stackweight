import type { Metadata } from "next";
import { AlertsScreen } from "@/components/alerts/AlertsScreen";

export const metadata: Metadata = { title: "Alerts" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <AlertsScreen org={org} slug={project} />;
}
