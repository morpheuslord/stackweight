import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ApiNotWiredError } from "@/lib/api/errors";

interface QueryStateProps {
  query: Pick<UseQueryResult, "isPending" | "isError" | "error">;
  /** Plural noun for messages, for example "projects". */
  what: string;
  empty?: string | null;
  children: ReactNode;
}

/** Loading, error and empty states in one place, with messages that say what to do. */
export function QueryState({ query, what, empty, children }: QueryStateProps) {
  if (query.isPending) {
    return (
      <div role="status" className="rounded-panel border border-line bg-surface p-8 text-ink-3">
        Loading {what}
      </div>
    );
  }
  if (query.isError) {
    const error = query.error;
    const notWired = error instanceof ApiNotWiredError;
    return (
      <div
        role="alert"
        className="rounded-panel border border-band-high bg-band-high-weak p-5 text-ink"
      >
        <p className="font-medium">Could not load {what}.</p>
        <p className="mt-1 text-caption text-ink-2">
          {notWired
            ? error.message
            : `${error?.message ?? "Unknown error"}. Reload the page to try again.`}
        </p>
      </div>
    );
  }
  if (empty) {
    return (
      <div className="rounded-panel border border-dashed border-line-strong p-8 text-ink-2">
        {empty}
      </div>
    );
  }
  return <>{children}</>;
}
