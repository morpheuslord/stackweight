import type { Metadata } from "next";
import { ActivateScreen } from "@/components/account/ActivateScreen";

export const metadata: Metadata = { title: "Connect a terminal" };

export default function ActivatePage() {
  return <ActivateScreen />;
}
