import { CircleAlert, Info, TriangleAlert, CircleCheck } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type Tone = "info" | "warn" | "err" | "ok";

const ICON = { info: Info, warn: TriangleAlert, err: CircleAlert, ok: CircleCheck } as const;

/** A boxed sentence: information in grey, a warning in amber, an error in red. */
export function Note({
  tone = "info",
  children,
  className,
  role,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
  role?: "alert" | "status";
}) {
  const Icon = ICON[tone];
  return (
    <div role={role} className={cn("note", tone !== "info" && tone, className)}>
      <Icon aria-hidden size={15} strokeWidth={1.75} />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
