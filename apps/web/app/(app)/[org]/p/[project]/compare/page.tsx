import type { Metadata } from "next";
import { CompareScreen } from "@/components/compare/CompareScreen";

export const metadata: Metadata = { title: "What changed" };

export default async function Page({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <CompareScreen org={org} slug={project} />;
}
