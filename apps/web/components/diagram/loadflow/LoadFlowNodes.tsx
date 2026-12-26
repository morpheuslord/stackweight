"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { ArrowRightToLine, Globe } from "lucide-react";
import { useState } from "react";
import { RackInline, RackRow, RackTag } from "@/components/scaling/RackRow";
import { Meter } from "@/components/ui/Meter";
import { cn } from "@/lib/cn";
import { count, percent } from "@/lib/format";
import { peakWords } from "@/lib/scaling";
import { shareLabel, type LoadFlowNode } from "@/lib/diagram/loadflow";
import { serviceTag } from "@/lib/diagram/tag";
import { shortName } from "../ResourceNode";
import { useLoadFlow } from "./context";

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

export interface LfNodeData extends Record<string, unknown> {
  node: LoadFlowNode;
}

export interface OffPathEntry {
  address: string;
  label: string;
  type: string;
  free: boolean;
}

export interface OffPathData extends Record<string, unknown> {
  entries: OffPathEntry[];
  width: number;
}

export interface ColumnData extends Record<string, unknown> {
  title: string;
  width: number;
}

export type LfFlowNode = Node<LfNodeData, "lfDriver" | "lfResource" | "lfOutside">;
export type ColumnFlowNode = Node<ColumnData, "lfColumn">;
export type OffPathFlowNode = Node<OffPathData, "lfOffPath">;

function Handles() {
  return (
    <>
      <Handle type="target" position={Position.Left} className={HANDLE} isConnectable={false} />
      <Handle type="source" position={Position.Right} className={HANDLE} isConnectable={false} />
    </>
  );
}

/** Fades a node off the traced path with colour, never with CSS opacity. */
function useDim(id: string): boolean {
  const { onTrace } = useLoadFlow();
  return onTrace !== null && !onTrace.nodes.has(id);
}

/** An entry: one driver, its total rate and the actions it starts. */
export function DriverNodeView({ id, data }: NodeProps<LfFlowNode>) {
  const { traced, hoverDriver } = useLoadFlow();
  const n = data.node;
  const d = n.driver;
  const dim = useDim(id);
  const on = traced === n.label;
  const actions = d?.actions ?? [];
  return (
    <div
      onMouseEnter={() => {
        hoverDriver(n.label);
      }}
      onMouseLeave={() => {
        hoverDriver(null);
      }}
      data-traced={on || undefined}
      data-dim={dim || undefined}
      className={cn(
        "relative flex cursor-pointer flex-col rounded-node border bg-surface px-2.5 pt-2 pb-2 text-left shadow-[var(--shadow-1)] transition-[border-color,background-color] duration-150",
        on ? "border-[1.5px] border-ink" : "border-line-strong",
        dim && "border-line bg-canvas shadow-none",
      )}
      style={{ width: n.width, height: n.height }}
      title={
        on
          ? "Showing only this driver's path. Press again to show all traffic."
          : "Trace this driver's path"
      }
    >
      <Handles />
      <div className="flex min-w-0 items-center gap-1.5">
        <ArrowRightToLine aria-hidden size={13} className="shrink-0 text-ink-3" />
        <span
          className={cn(
            "min-w-0 truncate font-mono text-[12px] font-semibold",
            dim ? "text-ink-3" : "text-ink",
          )}
        >
          {n.label}
        </span>
        {on ? (
          <span className="ml-auto shrink-0 rounded-[3px] bg-ink px-1 font-mono text-[9.5px] leading-[14px] text-paper">
            traced
          </span>
        ) : null}
      </div>
      <div
        className={cn(
          "type-figure mt-1 text-[18px] leading-none font-semibold",
          dim ? "text-ink-3" : "text-ink",
        )}
      >
        {count(d?.per_second ?? 0)}/s
      </div>
      <div className="mt-1 truncate text-[10.5px] text-ink-3">
        {d?.per && d.per_count !== null
          ? `${count(d.value)} per ${d.per.replace(/s$/, "")} · ${count(d.per_count)} ${d.per}`
          : d?.kind === "count"
            ? `${count(d.value)} ${n.label}`
            : "at average load"}
      </div>
      <div
        className="mt-auto truncate font-mono text-[10px] text-ink-2"
        title={actions.map((a) => `${a.name} ${count(a.per_second)}/s`).join(", ")}
      >
        {actions.map((a) => a.name).join(" · ")}
      </div>
    </div>
  );
}

/** The top bottlenecks: rank 1 says "full first" above the node, 2 and 3 sit on its corner. */
function RankBadge({ rank }: { rank: number }) {
  const words = rank === 1 ? "Most load, bottleneck rank 1" : `Bottleneck rank ${String(rank)}`;
  return (
    <span
      className={cn(
        "absolute z-[3] flex h-[20px] items-center gap-1 rounded-full bg-ink text-[11px] font-semibold text-paper shadow-[0_0_0_2px_var(--canvas)]",
        rank === 1 ? "right-0 bottom-full mb-1.5 px-2" : "-top-2.5 -right-2.5 px-[6px]",
      )}
      title={words}
      aria-label={words}
    >
      {rank}
      {rank === 1 ? <span className="text-[10.5px] font-medium">full first</span> : null}
    </span>
  );
}

/** A resource on the path: its utilisation at peak (or its share bar) and its share of traffic. */
export function TrafficNodeView({ id, data, selected }: NodeProps<LfFlowNode>) {
  const { maxShare, peakFactor, parts, play } = useLoadFlow();
  const scaling = parts.get(id);
  const now = play?.at != null;
  const n = data.node;
  const dim = useDim(id);
  const tag = serviceTag(n.type ?? "");
  const name = shortName(n.label, tag);
  const words = now ? "" : peakWords(scaling);
  const scaled = words ? `, ${words}` : "";
  const traffic = n.inbound > 0 ? shareLabel(n.inbound, n.share) : "data only";
  return (
    <div
      data-dim={dim || undefined}
      className={cn(
        "relative flex flex-col rounded-node border bg-surface px-[9px] pt-2 pb-[7px] text-left shadow-[var(--shadow-1)] transition-[border-color,background-color] duration-150",
        n.rank === 1 && !selected ? "border-[1.5px] border-ink-2" : "border-line-2",
        dim && "border-line bg-canvas shadow-none",
        selected &&
          "border-[1.5px] border-ink shadow-[0_0_0_4px_color-mix(in_srgb,var(--ink)_9%,transparent),var(--shadow-2)]",
      )}
      style={{ width: n.width, height: n.height }}
    >
      <Handles />
      <div className="flex min-w-0 items-center gap-1.5">
        <span className="shrink-0 rounded-[3px] border border-line-2 px-[3px] font-mono text-[9.5px] leading-[14px] font-medium text-ink-3">
          {tag}
        </span>
        <span
          className={cn(
            "min-w-0 truncate text-[12.5px]",
            dim ? "font-medium text-ink-3" : "font-semibold text-ink",
          )}
          title={n.label}
        >
          {name}
        </span>
        {n.output ? (
          <span className="ml-auto shrink-0 font-mono text-[9.5px] text-ink-3">end</span>
        ) : null}
      </div>
      {n.utilisation !== null && n.band ? (
        <Meter
          className="mt-auto gap-1.5"
          muted={dim}
          value={n.utilisation}
          band={n.band}
          label={percent(n.utilisation)}
          name={`${n.label}: ${percent(n.utilisation)} ${now ? "now" : "at peak"}${scaled}`}
          thickness={6}
          labelClassName={cn("min-w-[34px] text-[12px] font-semibold", dim && "!text-ink-3")}
        />
      ) : (
        <div
          className="mt-auto flex items-center gap-1.5"
          title={`No capacity figure, so no utilisation. It takes ${percent(n.share)} of the stack's requests.`}
        >
          <span className="relative h-1.5 flex-1 rounded-[2px] bg-surface-3 shadow-[inset_0_0_0_1px_var(--line)]">
            <i
              aria-hidden
              className={cn(
                "absolute inset-y-0 left-0 rounded-[2px] transition-[width] duration-[var(--dur-meter)]",
                dim ? "bg-line-strong" : "bg-ink-2",
              )}
              style={{
                width: `${String(maxShare > 0 ? Math.round((n.share / maxShare) * 100) : 0)}%`,
              }}
            />
          </span>
          <span className="text-[10.5px] text-ink-3">no cap.</span>
        </div>
      )}
      <div
        className={cn("mt-1 truncate text-[11px]", dim ? "text-ink-3" : "text-ink-2")}
        title={
          now
            ? traffic
            : `${traffic}, at average load. Utilisation is at peak (×${count(peakFactor)})${scaled}.`
        }
      >
        {traffic}
      </div>
      {scaling ? (
        <RackRow parts={scaling} play={play} label={n.label} feed={now} size="md" />
      ) : null}
      {scaling ? <RackTag parts={scaling} play={play} /> : null}
      {n.rank ? <RankBadge rank={n.rank} /> : null}
    </div>
  );
}

/** Where traffic leaves the stack: the internet, or a third-party service. */
export function OutsideNodeView({ id, data }: NodeProps<LfFlowNode>) {
  const n = data.node;
  const dim = useDim(id);
  return (
    <div
      className={cn(
        "flex flex-col justify-center rounded-full border border-dashed bg-surface px-4 text-left",
        dim ? "border-line" : "border-line-strong",
      )}
      style={{ width: n.width, height: n.height }}
    >
      <Handles />
      <div className="flex min-w-0 items-center gap-1.5">
        <Globe aria-hidden size={13} className="shrink-0 text-ink-3" />
        <span
          className={cn("truncate text-[12.5px] font-semibold", dim ? "text-ink-3" : "text-ink")}
        >
          {n.label}
        </span>
      </div>
      <span className="ml-[19px] text-[11px] text-ink-3">
        {n.inbound > 0 ? `${count(n.inbound)}/s out` : "data out"}
      </span>
    </div>
  );
}

/** A column's title over it, like a drawing's zone note. */
export function ColumnNodeView({ data }: NodeProps<ColumnFlowNode>) {
  return (
    <div
      className="pointer-events-none border-b border-line pb-1 font-mono text-[10.5px] tracking-wide text-ink-3 uppercase"
      style={{ width: data.width }}
    >
      {data.title}
    </div>
  );
}

const PREVIEW = 8;

/** Resources the load definition sends no traffic to, set apart under the flow. */
export function OffPathNodeView({ data }: NodeProps<OffPathFlowNode>) {
  const { selectResource, parts, play } = useLoadFlow();
  const [open, setOpen] = useState(false);
  // Machines under the pods get no requests themselves, but they grow and shrink too.
  const all = data.entries.toSorted(
    (a, b) => Number(parts.has(b.address)) - Number(parts.has(a.address)),
  );
  const entries = open ? all : all.slice(0, PREVIEW);
  const managed = data.entries.filter((e) => !e.free).length;
  const free = data.entries.length - managed;
  return (
    <div
      className="nodrag nopan rounded-node border border-dashed border-line-strong bg-canvas px-3 py-2.5"
      style={{ width: data.width }}
    >
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[12.5px] font-semibold text-ink">Not on a traffic path</span>
        <span className="font-mono text-[11px] text-ink-3">
          {managed}
          {free ? ` + ${String(free)} free` : ""}
        </span>
        <span className="text-[11px] text-ink-3">Your load definition sends no traffic here.</span>
      </div>
      <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Resources not on a traffic path">
        {entries.map((e) => (
          <li key={e.address}>
            <button
              type="button"
              className="flex h-6 items-center gap-1 rounded-[4px] border border-line-2 bg-surface px-1.5 text-[11px] text-ink-2 hover:border-ink-3 hover:text-ink"
              onClick={() => {
                selectResource(e.address);
              }}
              title={e.address}
            >
              <span className="font-mono text-[9px] text-ink-3">{serviceTag(e.type)}</span>
              {e.label}
              {e.free ? <span className="text-[10px] text-ink-3">free</span> : null}
              <RackInline parts={parts.get(e.address)} play={play} label={e.label} />
            </button>
          </li>
        ))}
        {data.entries.length > PREVIEW ? (
          <li>
            <button
              type="button"
              aria-expanded={open}
              className="h-6 rounded-[4px] px-1.5 text-[11px] font-medium text-ink underline underline-offset-2"
              onClick={() => {
                setOpen((o) => !o);
              }}
            >
              {open ? "Show fewer" : `Show all ${String(data.entries.length)}`}
            </button>
          </li>
        ) : null}
      </ul>
    </div>
  );
}
