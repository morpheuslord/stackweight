import type { Metadata } from "next";
import { Landing } from "@/components/auth/Landing";

export const metadata: Metadata = { title: "Stackweight" };

/** Sends a signed-in person to their first organisation, or helps them create one. */
export default function Home() {
  return <Landing />;
}
