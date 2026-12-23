import type { Metadata } from "next";
import { ScansScreen } from "@/components/project/ScansScreen";

export const metadata: Metadata = { title: "Scans" };

export default async function ScansPage({
  params,
  searchParams,
}: {
  params: Promise<{ org: string; project: string }>;
  searchParams: Promise<{ compare?: string | string[] }>;
}) {
  const { org, project } = await params;
  const { compare } = await searchParams;
  return (
    <ScansScreen org={org} slug={project} compare={typeof compare === "string" ? compare : null} />
  );
}
