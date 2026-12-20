import type { Metadata } from "next";
import { InviteAccept } from "@/components/auth/InviteAccept";

export const metadata: Metadata = { title: "Join an organisation", referrer: "no-referrer" };

export default async function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <InviteAccept token={token} />;
}
