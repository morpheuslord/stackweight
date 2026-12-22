"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Globe, User } from "lucide-react";
import { cn } from "@/lib/cn";
import { externalWidth, type ExternalFlowNode } from "@/lib/diagram/types";

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

/** People or third-party services outside the stack: a pill. */
export function ExternalNodeView({ data, selected }: NodeProps<ExternalFlowNode>) {
  const Icon = data.external.kind === "actor" ? User : Globe;
  return (
    <div
      className={cn(
        "flex h-9 items-center justify-center gap-1.5 rounded-full border bg-surface px-3 text-[12px] font-medium text-ink",
        selected ? "border-[1.5px] border-ink" : "border-line-strong",
      )}
      style={{ width: externalWidth(data.external.label) }}
    >
      <Handle type="target" position={Position.Top} className={HANDLE} isConnectable={false} />
      <Icon aria-hidden size={14} className="shrink-0 text-ink-2" />
      <span className="truncate">{data.external.label}</span>
      <Handle type="source" position={Position.Bottom} className={HANDLE} isConnectable={false} />
    </div>
  );
}
