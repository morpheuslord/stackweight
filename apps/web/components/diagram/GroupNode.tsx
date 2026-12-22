"use client";

import { Minus } from "lucide-react";
import type { NodeProps } from "@xyflow/react";
import { cn } from "@/lib/cn";
import type { GroupNode as GNode } from "@/lib/diagram/types";
import { useDiagram } from "./context";

const FRAME: Record<GNode["data"]["kind"], string> = {
  provider: "border-line-strong/70 bg-transparent",
  region: "border-line-2 bg-transparent",
  network: "border-line-2 bg-transparent",
  zone: "border-dashed border-line-strong/80 bg-transparent",
  subnet: "border-line bg-surface/60",
};

const KIND_LABEL = {
  provider: "provider",
  region: "region",
  network: "network",
  zone: "zone",
  subnet: "subnet",
};

/** Containment frame with its label and a collapse button. */
export function GroupNodeView({ id, data }: NodeProps<GNode>) {
  const { toggleGroup } = useDiagram();
  return (
    <div className={cn("h-full w-full rounded-panel border", FRAME[data.kind])}>
      <div className="flex items-center gap-1.5 px-2.5 pt-1.5 font-mono text-[11px]">
        <span className="font-medium text-ink-2">{data.label}</span>
        <span className="text-ink-3">{KIND_LABEL[data.kind]}</span>
        {data.kind === "zone" || data.kind === "subnet" || data.kind === "network" ? (
          <button
            type="button"
            onClick={() => {
              toggleGroup(id);
            }}
            aria-label={`Collapse ${data.label}`}
            className="nodrag ml-auto rounded-chip p-0.5 text-ink-3 hover:bg-surface-3 hover:text-ink"
          >
            <Minus aria-hidden size={12} />
          </button>
        ) : null}
      </div>
    </div>
  );
}
