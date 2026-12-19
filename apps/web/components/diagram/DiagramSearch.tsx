"use client";

import { Search } from "lucide-react";
import { useId, useState } from "react";
import type { GraphResource } from "@/lib/api/types";

/** Type a name or address and press Enter to jump to that resource. */
export function DiagramSearch({
  resources,
  onFound,
}: {
  resources: GraphResource[];
  onFound: (address: string) => void;
}) {
  const listId = useId();
  const [q, setQ] = useState("");
  const [miss, setMiss] = useState(false);
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    const needle = q.trim().toLowerCase();
    const hit =
      resources.find(
        (r) => r.address.toLowerCase() === needle || r.label.toLowerCase() === needle,
      ) ??
      resources.find(
        (r) => r.address.toLowerCase().includes(needle) || r.label.toLowerCase().includes(needle),
      );
    setMiss(!hit);
    if (hit) onFound(hit.address);
  };
  return (
    <form role="search" onSubmit={submit} className="relative">
      <Search
        aria-hidden
        size={14}
        className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-ink-3"
      />
      <input
        aria-label="Find a resource"
        aria-invalid={miss || undefined}
        list={listId}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setMiss(false);
        }}
        placeholder="Find a resource"
        className="h-8 w-[220px] rounded-control border border-line-strong bg-surface pr-2 pl-8 text-caption text-ink placeholder:text-ink-3 aria-[invalid=true]:border-band-high"
      />
      <datalist id={listId}>
        {resources.map((r) => (
          <option key={r.address} value={r.address}>
            {r.label}
          </option>
        ))}
      </datalist>
      <span role="status" className="sr-only">
        {miss ? "No resource matches. Try part of the address." : ""}
      </span>
    </form>
  );
}
