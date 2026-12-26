import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/**
 * A wide table on a narrow screen scrolls in its own box. The box takes the focus, so the arrow
 * keys move it too, and has a name.
 */
export function ScrollBox({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={cn("relative overflow-x-auto", className)}
      tabIndex={0}
      role="region"
      aria-label={`${label}, table`}
    >
      {children}
    </div>
  );
}
