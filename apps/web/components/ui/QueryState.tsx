import type { UseQueryResult } from "@tanstack/react-query";
import { AlertTriangle, RotateCw } from "lucide-react";
import type { ReactNode } from "react";
import { ApiNotWiredError } from "@/lib/api/errors";

interface QueryStateProps {
  query: Pick<UseQueryResult, "isPending" | "isError" | "error"> &
    Partial<Pick<UseQueryResult, "refetch" | "isFetching">>;
  /** Plural noun for messages, for example "projects". */
  what: string;
  empty?: string | null;
  /** Rows in the loading skeleton. */
  rows?: number;
  children: ReactNode;
}

/** Placeholder bars in the shape of a sheet with rows, while data loads. */
export function Skeleton({ label, rows = 4 }: { label: string; rows?: number }) {
  return (
    <div
      role="status"
      aria-label={label}
      className="flex flex-col gap-px overflow-hidden rounded-panel border border-line bg-line"
    >
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-4 bg-surface px-5 py-4">
          <span
            className="h-3 animate-pulse rounded-chip bg-surface-3"
            style={{ width: `${String(22 + ((i * 17) % 23))}%` }}
          />
          <span className="h-3 w-1/6 animate-pulse rounded-chip bg-surface-3" />
          <span className="ml-auto h-4 w-14 animate-pulse rounded-chip bg-surface-3" />
        </div>
      ))}
    </div>
  );
}

/** An empty title block, drawn in hairlines: nothing here yet. */
export function EmptyMark() {
  return (
    <svg aria-hidden viewBox="0 0 64 40" className="h-10 w-16 shrink-0 text-line-strong">
      <rect x="0.5" y="0.5" width="63" height="39" rx="3" fill="none" stroke="currentColor" />
      <path d="M0.5 28h63M40 28v11.5M6 9h26M6 17h18" stroke="currentColor" />
      <path d="M44 6l12 14M56 6L44 20" stroke="currentColor" strokeDasharray="2 2" />
    </svg>
  );
}

/** Loading, error and empty states in one place, with messages that say what to do. */
export function QueryState({ query, what, empty, rows, children }: QueryStateProps) {
  if (query.isPending) {
    return <Skeleton label={`Loading ${what}`} rows={rows} />;
  }
  if (query.isError) {
    const error = query.error;
    const notWired = error instanceof ApiNotWiredError;
    const refetch = query.refetch;
    return (
      <div
        role="alert"
        className="flex items-start gap-3 rounded-panel border border-band-high bg-band-high-weak p-5 text-ink"
      >
        <AlertTriangle aria-hidden size={18} className="mt-0.5 shrink-0 text-band-high" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">Could not load {what}.</p>
          <p className="mt-1 max-w-[75ch] text-caption text-ink-2">
            {notWired
              ? error.message
              : `${(error?.message ?? "Unknown error").replace(/\.$/, "")}. Try again, or reload the page.`}
          </p>
        </div>
        {refetch && !notWired ? (
          <button
            type="button"
            onClick={() => {
              void refetch();
            }}
            disabled={query.isFetching}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-control border border-line-strong bg-surface px-2.5 text-caption font-medium text-ink hover:bg-surface-2 disabled:opacity-55"
          >
            <RotateCw
              aria-hidden
              size={13}
              className={query.isFetching ? "animate-spin" : undefined}
            />
            Try again
          </button>
        ) : null}
      </div>
    );
  }
  if (empty) {
    return (
      <div className="flex items-center gap-4 rounded-panel border border-dashed border-line-strong p-6 text-ink-2">
        <EmptyMark />
        <p className="max-w-[65ch]">{empty}</p>
      </div>
    );
  }
  return <>{children}</>;
}
