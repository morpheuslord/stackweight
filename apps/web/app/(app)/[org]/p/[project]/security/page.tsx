import type { Metadata } from "next";
import { SecurityScreen } from "@/components/security/SecurityScreen";

export const metadata: Metadata = { title: "Security map" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <SecurityScreen org={org} slug={project} />;
}
