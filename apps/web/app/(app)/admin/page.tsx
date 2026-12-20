import type { Metadata } from "next";
import { AdminScreen } from "@/components/admin/AdminScreen";

export const metadata: Metadata = { title: "Instance administration" };

export default function AdminPage() {
  return <AdminScreen />;
}
