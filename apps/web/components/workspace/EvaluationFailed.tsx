"use client";

import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";

/**
 * An evaluation that failed: what the server said and a way to ask again. As a `banner` it
 * sits above an older result that stays on screen; otherwise it takes the result's place.
 */
export function EvaluationFailed({
  message,
  onRetry,
  banner = false,
}: {
  message: string;
  onRetry: () => void;
  banner?: boolean;
}) {
  return (
    <div
      role="alert"
      className={cn(
        "flex flex-wrap items-center gap-3 bg-error-weak text-caption text-ink",
        banner ? "border-b border-line px-4 py-1.5" : "rounded-md border border-line p-4",
      )}
    >
      <span>
        {banner
          ? "The latest change could not be evaluated. "
          : "The scenario could not be evaluated. "}
        {message}
      </span>
      <Button size="sm" variant="secondary" className="ml-auto" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}
