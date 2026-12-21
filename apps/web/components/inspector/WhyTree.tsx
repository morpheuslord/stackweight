"use client";

import { ChevronRight } from "lucide-react";
import { useState } from "react";
import type { TraceNode } from "@/lib/api/types";
import { count } from "@/lib/format";

/** The derivation of a number, down to driver values and benchmark sources, as nested disclosures. */
export function WhyTree({ node, depth = 0 }: { node: TraceNode; depth?: number }) {
  const [open, setOpen] = useState(depth < 2);
  const hasChildren = node.children.length > 0;
  const body = (
    <>
      <span className="tnum font-semibold text-code-ink">
        {node.value === null ? "unknown" : count(node.value)}
      </span>{" "}
      <span className="text-code-muted">{node.unit}</span>{" "}
      <span className="text-code-ink">{node.label}</span>
      {node.expression ? <span className="text-code-muted"> = {node.expression}</span> : null}
      {node.source ? (
        node.source.url ? (
          <a href={node.source.url} className="ml-1 text-[var(--code-key)] underline">
            {node.source.label}
          </a>
        ) : (
          <span className="ml-1 text-[var(--code-key)]">from {node.source.label}</span>
        )
      ) : null}
    </>
  );
  return (
    <li className="list-none">
      {hasChildren ? (
        <button
          type="button"
          aria-expanded={open}
          onClick={() => {
            setOpen((o) => !o);
          }}
          className="flex min-h-6 w-full items-start gap-1 rounded py-[3px] text-left hover:bg-white/5"
        >
          <ChevronRight
            aria-hidden
            size={12}
            className={`mt-[3px] shrink-0 text-code-muted transition-transform ${open ? "rotate-90" : ""}`}
          />
          <span>{body}</span>
        </button>
      ) : (
        <span className="block py-[3px] pl-4">{body}</span>
      )}
      {hasChildren && open ? (
        <ul className="ml-3 border-l border-white/10 pl-2">
          {node.children.map((c, i) => (
            <WhyTree key={`${c.label}-${String(i)}`} node={c} depth={depth + 1} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}
