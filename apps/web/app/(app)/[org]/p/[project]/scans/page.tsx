import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { HistoryScreen } from "@/components/history/HistoryScreen";

export const metadata: Metadata = { title: "History" };

export default async function HistoryPage({
  params,
  searchParams,
}: {
  params: Promise<{ org: string; project: string }>;
  searchParams: Promise<Partial<Record<"compare" | "new" | "branch", string | string[]>>>;
}) {
  const { org, project } = await params;
  const { compare, new: openNew, branch } = await searchParams;
  // Links from before the comparison had a page of its own.
  if (typeof compare === "string")
    redirect(`/${org}/p/${project}/compare?to=${encodeURIComponent(compare)}`);
  return (
    <HistoryScreen
      org={org}
      slug={project}
      openNew={openNew === "1"}
      onBranch={typeof branch === "string" ? branch : ""}
    />
  );
}
