"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Globe, Users } from "lucide-react";
import type { ExternalFlowNode } from "@/lib/diagram/types";

/** People or third-party services outside the stack. */
export function ExternalNodeView({ data }: NodeProps<ExternalFlowNode>) {
  const Icon = data.external.kind === "actor" ? Users : Globe;
  return (
    <div className="flex h-[52px] w-[132px] items-center gap-2 rounded-full border border-line-strong bg-surface px-3.5 shadow-[var(--shadow-1)]">
      <Handle type="target" position={Position.Left} className="!opacity-0" isConnectable={false} />
      <Icon aria-hidden size={16} className="text-ink-2" />
      <span className="text-control font-medium">{data.external.label}</span>
      <Handle
        type="source"
        position={Position.Right}
        className="!opacity-0"
        isConnectable={false}
      />
    </div>
  );
}
