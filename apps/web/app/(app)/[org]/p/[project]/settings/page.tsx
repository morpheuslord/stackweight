import type { Metadata } from "next";
import { ProjectSettingsScreen } from "@/components/settings/ProjectSettingsScreen";

export const metadata: Metadata = { title: "Project settings" };

export default async function SettingsPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <ProjectSettingsScreen org={org} slug={project} />;
}
