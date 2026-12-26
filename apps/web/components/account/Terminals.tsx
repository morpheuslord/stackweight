"use client";

import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { ErrorNote } from "@/components/ui/ErrorNote";
import { QueryState } from "@/components/ui/QueryState";
import { useDisconnect, useTerminals } from "@/lib/api/hooks/history";
import { ago, shortDate } from "@/lib/format";
import { now } from "@/lib/now";

/** The terminals signed in as this person, and a way to put each one out. */
export function Terminals() {
  const terminals = useTerminals();
  const remove = useDisconnect();
  return (
    <QueryState query={terminals} what="your terminals" rows={2}>
      {terminals.data?.length ? (
        <ul className="flex flex-col">
          {terminals.data.map((t) => (
            <li
              key={t.id}
              className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line py-3 first:border-t-0 first:pt-0"
            >
              <span className="min-w-0 flex-1 basis-60">
                <span className="block font-medium break-words">{t.name}</span>
                <span className="text-caption text-ink-3">
                  Signed in {shortDate(t.created_at)},{" "}
                  {t.last_used_at ? `last used ${ago(t.last_used_at, now())}` : "not used yet"}.
                  Ends {shortDate(t.expires_at)}.{t.changes ? " It may change projects." : ""}
                </span>
              </span>
              <Button
                size="sm"
                aria-label={`Disconnect ${t.name}`}
                pending={remove.isPending && remove.variables === t.id}
                onClick={() => {
                  remove.mutate(t.id);
                }}
              >
                Disconnect
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-control text-ink-2">
          None. To connect one, run <code>stackweight login</code> there and type its code at{" "}
          <Link className="link" href="/activate">
            /activate
          </Link>
          .
        </p>
      )}
      <ErrorNote error={remove.error} />
    </QueryState>
  );
}
