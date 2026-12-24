"use client";

import { Minus } from "lucide-react";
import type { NodeProps } from "@xyflow/react";
import { cn } from "@/lib/cn";
import { providerLabel } from "@/lib/providers";
import type { GroupNode as GNode } from "@/lib/diagram/types";
import { useDiagram } from "./context";

/** Hairline frames: each level of containment drawn a little differently. */
const FRAME: Record<GNode["data"]["kind"], string> = {
  provider: "rounded-[12px] border-line-strong",
  region: "rounded-[12px] border-line-2",
  network: "rounded-[12px] border-line-2 bg-[color-mix(in_srgb,var(--surface)_35%,transparent)]",
  zone: "rounded-[10px] border-dashed border-line-strong/90",
  subnet: "rounded-node border-line bg-[color-mix(in_srgb,var(--surface-3)_45%,transparent)]",
};

const FOLDABLE = new Set(["network", "zone", "subnet"]);

/** The frame's mono label: "AWS", "ap-south-1, Mumbai", "vpc main vpc-0a1f", "az a ap-south-1a". */
function frameLabel(kind: GNode["data"]["kind"], label: string, key: string) {
  if (kind === "provider") return { main: providerLabel(key), sub: null };
  const sub =
    (kind === "zone" || kind === "network") && key !== label && !label.includes(key) ? key : null;
  return { main: label, sub };
}

/** A containment frame with its label on the top rule and a fold button. */
export function GroupNodeView({ id, data }: NodeProps<GNode>) {
  const { toggleGroup } = useDiagram();
  const { main, sub } = frameLabel(data.kind, data.label, data.key);
  const inside = data.kind === "subnet";
  return (
    <div className={cn("relative h-full w-full border", FRAME[data.kind])}>
      <span
        className={cn(
          "absolute flex items-center gap-1.5 font-mono leading-4 font-medium whitespace-nowrap",
          inside
            ? "top-1 left-1.5 text-[10.5px] text-ink-3"
            : "-top-[9px] left-3 bg-canvas px-1.5 text-[11px]",
          data.kind === "provider" ? "text-ink" : "text-ink-3",
        )}
      >
        {main}
        {sub ? <span className="font-normal text-ink-3">{sub}</span> : null}
      </span>
      {FOLDABLE.has(data.kind) ? (
        <button
          type="button"
          onClick={() => {
            toggleGroup(id);
          }}
          aria-label={`Collapse ${data.label}`}
          title={`Fold ${data.label} to one line`}
          className={cn(
            "nodrag absolute grid size-4 place-items-center rounded-[4px] text-ink-3 hover:bg-surface-3 hover:text-ink focus-visible:shadow-[var(--ring)] focus-visible:outline-none",
            inside ? "top-1 right-1" : "-top-2 right-3 bg-canvas",
          )}
        >
          <Minus aria-hidden size={11} />
        </button>
      ) : null}
    </div>
  );
}
