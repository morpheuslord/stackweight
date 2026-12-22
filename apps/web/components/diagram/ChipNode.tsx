"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Plus } from "lucide-react";
import { cn } from "@/lib/cn";
import type { ChipNode as CNode } from "@/lib/diagram/types";
import { money } from "@/lib/format";
import { useDiagram } from "./context";

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

/** A folded frame, or the free resources of a frame. Pressing it unfolds them. */
export function ChipNodeView({ id, data }: NodeProps<CNode>) {
  const { toggleGroup, expandChip } = useDiagram();
  const free = data.kind === "free";
  return (
    <>
      <Handle type="target" position={Position.Top} className={HANDLE} isConnectable={false} />
      <button
        type="button"
        onClick={() => {
          if (free) expandChip(id);
          else toggleGroup(data.groupId);
        }}
        className={cn(
          "nodrag flex h-[28px] w-[120px] items-center gap-1.5 rounded-[7px] border px-2 text-left text-[12px] hover:border-ink focus-visible:shadow-[var(--ring)] focus-visible:outline-none",
          free
            ? "border-dashed border-line-strong bg-canvas text-ink-3"
            : "border-line-2 bg-surface shadow-[var(--shadow-1)]",
        )}
        title={
          free
            ? `${String(data.count)} free resources: no cost, no load`
            : `${data.label}: ${String(data.count)} resources${data.monthly ? `, ${money(data.monthly)} a month` : ""}`
        }
        aria-label={
          free
            ? `Show ${String(data.count)} free resources`
            : `Expand ${data.label}, ${String(data.count)} resources`
        }
      >
        <Plus aria-hidden size={12} className="shrink-0 text-ink-2" />
        <span className="min-w-0 truncate">
          <span className="font-semibold text-ink">{free ? String(data.count) : data.label}</span>{" "}
          {free ? "free" : `· ${String(data.count)}`}
        </span>
        {!free && data.monthly ? (
          <span className="type-figure ml-auto shrink-0 font-semibold text-ink-2">
            {money(data.monthly)}
          </span>
        ) : null}
      </button>
      <Handle type="source" position={Position.Bottom} className={HANDLE} isConnectable={false} />
    </>
  );
}
