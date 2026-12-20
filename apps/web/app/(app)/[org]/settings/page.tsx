import type { Metadata } from "next";
import { OrgSettingsScreen } from "@/components/org/OrgSettingsScreen";

export const metadata: Metadata = { title: "Organisation settings" };

export default async function OrgSettingsPage({ params }: { params: Promise<{ org: string }> }) {
  const { org } = await params;
  return <OrgSettingsScreen slug={org} />;
}
