import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** Code surface for commands and traces: a near-paper inset, mono, in both themes. */
export function CodeBlock({
  children,
  className,
  label,
}: {
  children: ReactNode;
  className?: string;
  label?: string;
}) {
  return (
    <pre aria-label={label} tabIndex={0} className={cn("code", className)}>
      {children}
    </pre>
  );
}
