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
    <form
      role="search"
      onSubmit={submit}
      className={`input-wrap sm w-[230px] min-w-[130px] shrink bg-surface shadow-[var(--shadow-1)] ${miss ? "err" : ""}`}
    >
      <Search aria-hidden size={14} />
      <input
        aria-label="Find a resource"
        aria-invalid={miss || undefined}
        list={listId}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setMiss(false);
        }}
        placeholder="Jump to a resource"
        data-diagram-search
      />
      <kbd className="kbd">/</kbd>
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
