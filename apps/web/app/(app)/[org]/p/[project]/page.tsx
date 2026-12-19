import type { Metadata } from "next";
import { ProjectHome } from "@/components/project/ProjectHome";

export const metadata: Metadata = { title: "Project" };

export default async function ProjectPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <ProjectHome org={org} slug={project} />;
}
