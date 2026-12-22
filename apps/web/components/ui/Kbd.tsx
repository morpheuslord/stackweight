import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** A key cap, for shortcuts written next to a control. */
export function Kbd({ children, className }: { children: ReactNode; className?: string }) {
  return <kbd className={cn("kbd", className)}>{children}</kbd>;
}
