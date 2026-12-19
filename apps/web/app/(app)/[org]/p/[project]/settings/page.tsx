import type { Metadata } from "next";
import { AccessScreen } from "@/components/settings/AccessScreen";

export const metadata: Metadata = { title: "Access and agent keys" };

export default async function SettingsPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <AccessScreen org={org} slug={project} />;
}
