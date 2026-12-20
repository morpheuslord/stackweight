import type { Metadata } from "next";
import { BenchmarksScreen } from "@/components/benchmarks/BenchmarksScreen";

export const metadata: Metadata = { title: "Benchmarks" };

export default async function BenchmarksPage({
  params,
}: {
  params: Promise<{ org: string; project: string }>;
}) {
  const { org, project } = await params;
  return <BenchmarksScreen org={org} slug={project} />;
}
