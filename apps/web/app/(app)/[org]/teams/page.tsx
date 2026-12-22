import type { Metadata } from "next";
import { OrgScreen } from "@/components/org/OrgScreen";

export const metadata: Metadata = { title: "Teams" };

export default async function Page({ params }: { params: Promise<{ org: string }> }) {
  const { org } = await params;
  return <OrgScreen slug={org} section="teams" />;
}
