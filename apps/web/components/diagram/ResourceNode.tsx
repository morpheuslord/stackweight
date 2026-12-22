"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Meter } from "@/components/ui/Meter";
import { cn } from "@/lib/cn";
import type { ResourceNode as RNode } from "@/lib/diagram/types";
import { serviceTag } from "@/lib/diagram/tag";
import { percent, signedMoney } from "@/lib/format";
import { useDiagram } from "./context";

const CLASS_ATTRS = [
  "instance_type",
  "instance_class",
  "load_balancer_type",
  "storage_class",
  "price_class",
];

/** A resource on the diagram: name, class, lens meter, security groups and cost. */
export function ResourceNodeView({ id, data, selected, type }: NodeProps<RNode>) {
  const { styles, costs, deltas, securityGroupLabels } = useDiagram();
  const r = data.resource;
  const style = styles.nodes[id] ?? {};
  const cost = costs[r.derived?.parent ?? id];
  const excluded = cost?.state === "excluded";
  const cls = CLASS_ATTRS.map((a) => r.attributes[a]?.value).find((v) => typeof v === "string");
  const delta = deltas?.[id];
  const derived = type === "derived";
  return (
    <div
      className={cn(
        "relative flex h-[84px] w-[188px] flex-col gap-1 rounded-node border bg-surface px-2.5 pt-2 pb-1.5 text-left shadow-[var(--shadow-node)]",
        derived ? "border-dashed border-line-strong" : "border-line-2",
        style.outline && "outline-2 outline-offset-2 outline-band-high",
        selected && "border-ink ring-1 ring-ink ring-offset-0 shadow-[var(--shadow-2)]",
        // Faded nodes recede through a quieter frame and muted meter, while their text keeps AA contrast.
        (style.faded || excluded) && "border-line bg-surface-2 shadow-none",
      )}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!size-1.5 !min-h-0 !min-w-0 !border-0 !bg-transparent"
        isConnectable={false}
      />
      <div className="flex items-center gap-1.5">
        <span className="tag">{serviceTag(r.type)}</span>
        <span
          className={cn(
            "min-w-0 flex-1 truncate text-[13px] font-semibold",
            style.faded || excluded ? "text-ink-3" : "text-ink",
          )}
        >
          {r.label}
        </span>
        {style.rank ? (
          <span
            className="rounded-chip bg-band-high px-1 text-micro font-bold text-paper"
            title={`Bottleneck rank ${String(style.rank)}`}
          >
            #{style.rank}
          </span>
        ) : style.label ? (
          <span className="type-figure text-caption text-ink-2">{style.label}</span>
        ) : null}
      </div>
      <div className="flex items-center gap-1.5 truncate font-mono text-[10.5px] text-ink-3">
        {derived ? <span className="font-semibold text-ink-2">derived</span> : null}
        <span className="truncate">
          {excluded ? "excluded in this scenario" : (cls ?? r.type.replace(/^aws_/, ""))}
        </span>
      </div>
      {style.bar ? (
        <Meter
          muted={Boolean(style.faded)}
          value={style.bar.value}
          band={style.bar.band}
          segments={style.bar.segments}
          label={style.bar.label}
          name={`${r.label}: ${style.bar.label}`}
          ticks={Boolean(style.bar.band)}
          thickness={6}
        />
      ) : (
        <span className="text-micro text-ink-3">{excluded ? "" : "no capacity figure"}</span>
      )}
      <div className="flex items-center gap-1 overflow-hidden">
        {r.security_groups.map((sg) => (
          <span
            key={sg}
            className="rounded-chip border border-dashed border-line-strong px-1 font-mono text-[10px] leading-[14px] text-ink-2"
          >
            {securityGroupLabels[sg] ?? sg}
          </span>
        ))}
        {delta ? (
          <span className="ml-auto text-[10px] font-semibold text-ink-2">
            {signedMoney(delta.cost)}
            {delta.utilisation !== null
              ? `, ${delta.utilisation >= 0 ? "+" : ""}${percent(delta.utilisation)}`
              : ""}
          </span>
        ) : null}
      </div>
      <Handle
        type="source"
        position={Position.Right}
        className="!size-1.5 !min-h-0 !min-w-0 !border-0 !bg-transparent"
        isConnectable={false}
      />
    </div>
  );
}
