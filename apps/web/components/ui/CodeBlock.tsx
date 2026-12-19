import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** Dark code surface for commands and traces, in both themes. */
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
    <pre
      aria-label={label}
      tabIndex={0}
      className={cn(
        "overflow-x-auto rounded-control bg-code-bg px-4 py-3 text-caption leading-relaxed text-code-ink",
        className,
      )}
    >
      {children}
    </pre>
  );
}
