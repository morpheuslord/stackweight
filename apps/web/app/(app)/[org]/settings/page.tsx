import type { Metadata } from "next";
import { OrgScreen } from "@/components/org/OrgScreen";

export const metadata: Metadata = { title: "Organisation settings" };

export default async function OrgSettingsPage({ params }: { params: Promise<{ org: string }> }) {
  const { org } = await params;
  return <OrgScreen slug={org} section="settings" />;
}
