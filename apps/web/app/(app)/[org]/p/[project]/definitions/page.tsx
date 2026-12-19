import type { Metadata } from "next";
import { DefinitionsScreen } from "@/components/definitions/DefinitionsScreen";

export const metadata: Metadata = { title: "Definitions" };

export default async function DefinitionsPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <DefinitionsScreen org={org} slug={project} />;
}
