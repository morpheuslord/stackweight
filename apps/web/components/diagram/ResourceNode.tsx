"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";
import { TriangleAlert } from "lucide-react";
import { Meter } from "@/components/ui/Meter";
import { ReachMark } from "@/components/ui/ReachMark";
import { cn } from "@/lib/cn";
import { serviceTag } from "@/lib/diagram/tag";
import { RackRow, RackTag } from "@/components/scaling/RackRow";
import { RACK_ROW, RESOURCE_SIZE, type ResourceNode as RNode } from "@/lib/diagram/types";
import { money, percent, signedMoney } from "@/lib/format";
import type { NodeStyle } from "@/lib/lenses/types";
import { useDiagram } from "./context";

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

/** The name without a leading word that repeats its tag ("alarm db cpu" under ALARM). */
export function shortName(label: string, tag: string): string {
  const t = tag.toLowerCase();
  return label.toLowerCase().startsWith(`${t} `) ? label.slice(t.length + 1) : label;
}

/** A small figure: whole dollars, or cents under ten dollars ("$0.10"). */
function figure(n: number): string {
  return n > 0 && n < 10 ? money(n, { cents: true }) : money(n);
}

function CostBody({ cost }: { cost: NonNullable<NodeStyle["cost"]> }) {
  if (cost.state === "unknown")
    return (
      <div className="mt-auto flex items-center gap-1 text-[12.5px] font-semibold text-warn">
        <TriangleAlert aria-hidden size={12} />
        Unknown
      </div>
    );
  return (
    <div className="mt-auto">
      <div className="type-figure flex items-baseline gap-1 text-[15px] leading-none font-semibold text-ink">
        {figure(cost.monthly)}
        {cost.state === "partial" ? (
          <small className="text-[10.5px] font-medium text-ink-3" title={cost.note}>
            + {cost.note ? `${cost.note.split(" ")[0] ?? ""} ?` : "?"}
          </small>
        ) : (
          <small className="text-[10.5px] font-medium text-ink-3">/mo</small>
        )}
      </div>
      <div className="mt-1.5 h-[3px] overflow-hidden rounded-[2px] bg-surface-3">
        <i
          className="block h-full bg-ink transition-[width] duration-[var(--dur-meter)]"
          style={{ width: `${String(Math.round(Math.min(1, cost.share) * 100))}%` }}
        />
      </div>
    </div>
  );
}

function ReachBody({ reach }: { reach: NonNullable<NodeStyle["reach"]> }) {
  return (
    <div className="mt-auto flex items-center gap-1.5 text-[11.5px] font-medium text-ink">
      <ReachMark level={reach.level} />
      <span className="min-w-0 truncate">{reach.word}</span>
      {reach.finding ? (
        <TriangleAlert
          aria-label={reach.urgent ? "Open, and should not be" : "Worth a look"}
          className={cn("ml-auto shrink-0", reach.urgent ? "text-error" : "text-warn")}
          size={12}
        />
      ) : null}
    </div>
  );
}

/**
 * A resource on the diagram: its service tag and name (and address, for data stores), then
 * what the active lens says about it: a load meter, its monthly cost and share, or who can
 * reach it.
 */
export function ResourceNodeView({ id, data, selected, type }: NodeProps<RNode>) {
  const { styles, costs, deltas, lenses, parts, play } = useDiagram();
  const scaling = data.rack ? parts.get(id) : undefined;
  const r = data.resource;
  const style = styles.nodes[id] ?? {};
  const cost = costs[r.derived?.parent ?? id];
  const excluded = cost?.state === "excluded";
  const delta = deltas?.[id];
  const derived = type === "derived";
  const tag = serviceTag(r.type);
  const name = shortName(r.label, tag);
  const size = RESOURCE_SIZE[data.size];
  const compact = data.size === "compact";
  const faded = Boolean(style.faded) || excluded;
  const showCost = lenses.includes("cost") && !lenses.includes("load") && style.cost;
  const reach =
    (lenses.includes("access") || lenses.includes("security")) &&
    !lenses.includes("load") &&
    !lenses.includes("cost")
      ? style.reach
      : undefined;
  const notFullyPriced =
    lenses.includes("cost") && (style.cost?.state === "partial" || style.cost?.state === "unknown");

  const aside = (() => {
    if (delta)
      return (
        <span className="type-figure ml-auto shrink-0 text-[11px] font-semibold text-ink-2">
          {signedMoney(delta.cost)}
          {delta.utilisation !== null
            ? ` ${delta.utilisation >= 0 ? "+" : ""}${percent(delta.utilisation)}`
            : ""}
        </span>
      );
    if (compact) {
      if (r.free || cost?.state === "free")
        return <span className="ml-auto shrink-0 text-[10.5px] text-ink-3">free</span>;
      if (reach)
        return (
          <span className="ml-auto shrink-0 text-ink-2" title={reach.word}>
            <ReachMark level={reach.level} />
            <span className="sr-only">{reach.word}</span>
          </span>
        );
      if (lenses.includes("cost") && style.cost)
        return (
          <span className="type-figure ml-auto shrink-0 text-[12px] font-semibold text-ink">
            {style.cost.state === "unknown" ? "?" : figure(style.cost.monthly)}
          </span>
        );
      if (style.bar)
        return (
          <span
            className={cn(
              "type-figure ml-auto shrink-0 text-[12px] font-semibold",
              style.bar.band ? `t-${style.bar.band}` : "text-ink-2",
            )}
          >
            {style.bar.label}
          </span>
        );
      return null;
    }
    if (lenses.includes("cost") && lenses.includes("load") && style.cost)
      return (
        <span className="type-figure ml-auto shrink-0 text-[12px] font-semibold text-ink-2">
          {style.cost.state === "unknown" ? "?" : figure(style.cost.monthly)}
        </span>
      );
    return null;
  })();

  // One colour only: of two, the order of the stylesheet picks one, not the order here.
  const edge = (() => {
    if (selected) return "border-ink";
    if (faded) return "border-line";
    if (reach?.finding) return reach.urgent ? "border-error" : "border-warn";
    if (notFullyPriced) return "border-warn";
    if (style.outline) return "border-ink-2";
    return derived ? "border-line-strong" : "border-line-2";
  })();

  return (
    <div
      data-size={data.size}
      className={cn(
        "relative flex flex-col rounded-node border bg-surface text-left shadow-[var(--shadow-1)] transition-[border-color,box-shadow,background-color] duration-150",
        compact ? "flex-row items-center gap-1.5 px-2" : "px-[9px] pt-2 pb-[7px]",
        (derived || notFullyPriced) && "border-dashed",
        style.outline && !selected && "border-[1.5px]",
        edge,
        faded && "bg-canvas shadow-none",
        selected &&
          "border-[1.5px] shadow-[0_0_0_4px_color-mix(in_srgb,var(--ink)_9%,transparent),var(--shadow-2)]",
      )}
      style={{ width: size.width, height: size.height + (data.rack ? RACK_ROW : 0) }}
    >
      <Handle type="target" position={Position.Top} className={HANDLE} isConnectable={false} />
      <div className={cn("flex min-w-0 items-center gap-1.5", compact && "flex-1")}>
        <span className="shrink-0 rounded-[3px] border border-line-2 px-[3px] font-mono text-[9.5px] leading-[14px] font-medium text-ink-3">
          {tag}
        </span>
        <span
          className={cn(
            "min-w-0 truncate text-[12.5px]",
            faded ? "font-medium text-ink-2" : "font-semibold text-ink",
          )}
          title={r.label}
        >
          {name}
        </span>
        {aside}
      </div>
      {data.size === "large" ? (
        <div className="mt-px truncate font-mono text-[10.5px] text-ink-3" title={r.address}>
          {derived ? "derived · " : ""}
          {r.address}
        </div>
      ) : null}
      {compact ? null : excluded ? (
        <span className="mt-auto text-[11px] text-ink-3">excluded here</span>
      ) : reach ? (
        <ReachBody reach={reach} />
      ) : showCost && style.cost ? (
        <CostBody cost={style.cost} />
      ) : style.bar ? (
        <div className="mt-auto" title={style.bar.title}>
          <Meter
            className="gap-1.5"
            muted={faded}
            value={style.bar.value}
            band={style.bar.band}
            segments={style.bar.segments}
            label={style.bar.label}
            name={`${r.label}: ${style.bar.title ?? style.bar.label}`}
            ticks={Boolean(style.bar.band)}
            thickness={6}
            labelClassName={cn(
              "min-w-[32px] text-[12px] font-semibold",
              style.bar.share && "text-[11px] font-medium text-ink-2",
              faded && "!text-ink-3 font-medium",
            )}
          />
        </div>
      ) : style.note ? (
        <span className="mt-auto text-[10.5px] text-ink-3">{style.note}</span>
      ) : (
        <div className="mt-auto flex items-center gap-1.5" title="No capacity figure">
          <span className="no-cap h-1.5 flex-1 rounded-[2px]" aria-hidden />
          <span className="text-[10.5px] text-ink-3">no cap.</span>
        </div>
      )}
      {scaling ? <RackRow parts={scaling} play={play} label={r.label} /> : null}
      {scaling ? <RackTag parts={scaling} play={play} /> : null}
      {style.rank ? (
        <span
          className="absolute -top-2.5 -right-2.5 z-[3] grid size-[22px] place-items-center rounded-full bg-ink text-[11.5px] font-semibold text-paper shadow-[0_0_0_2px_var(--canvas)]"
          title={`Bottleneck rank ${String(style.rank)}`}
          aria-label={`Bottleneck rank ${String(style.rank)}`}
        >
          {style.rank}
        </span>
      ) : null}
      <Handle type="source" position={Position.Bottom} className={HANDLE} isConnectable={false} />
    </div>
  );
}
