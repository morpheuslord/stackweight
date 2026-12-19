"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Plus } from "lucide-react";
import type { ChipNode as CNode } from "@/lib/diagram/types";
import { money } from "@/lib/format";
import { useDiagram } from "./context";

/** A folded group or the free resources of a group. Pressing it unfolds them. */
export function ChipNodeView({ id, data }: NodeProps<CNode>) {
  const { toggleGroup, expandChip } = useDiagram();
  const free = data.kind === "free";
  return (
    <>
      <Handle type="target" position={Position.Left} className="!opacity-0" isConnectable={false} />
      <button
        type="button"
        onClick={() => {
          if (free) expandChip(id);
          else toggleGroup(data.groupId);
        }}
        className="nodrag flex h-[40px] w-[168px] items-center gap-2 rounded-full border border-line-strong bg-surface px-3 text-left text-caption hover:border-accent"
        aria-label={
          free
            ? `Show ${String(data.count)} free resources`
            : `Expand ${data.label}, ${String(data.count)} resources`
        }
      >
        <Plus aria-hidden size={13} className="shrink-0 text-accent" />
        <span className="min-w-0 truncate">
          <span className="font-semibold text-ink">
            {free ? `${String(data.count)} free` : data.label}
          </span>{" "}
          <span className="text-ink-3">
            {free
              ? "resources"
              : `${String(data.count)} resources${data.monthly ? `, ${money(data.monthly)}` : ""}`}
          </span>
        </span>
      </button>
      <Handle
        type="source"
        position={Position.Right}
        className="!opacity-0"
        isConnectable={false}
      />
    </>
  );
}
