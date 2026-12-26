"use client";

import { ReactFlow, type EdgeTypes, type NodeMouseHandler, type NodeTypes } from "@xyflow/react";
import { gsap } from "gsap";
import { useCallback, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { GraphView } from "@/lib/api/types";
import { ARROW_DIRECTION, nextInDirection } from "@/lib/diagram/keyboard";
import {
  DRIVER_PREFIX,
  LF_COLUMN_WIDTH,
  labelledLinks,
  traceOf,
  type LoadFlowModel,
} from "@/lib/diagram/loadflow";
import type { Play } from "@/components/scaling/usePlay";
import { shownRack } from "@/components/scaling/RackRow";
import { peakWords, rackWords, type Part } from "@/lib/scaling";
import { count, percent } from "@/lib/format";
import { reducedMotion, useGsap } from "@/lib/motion";
import { LoadFlowContext, type LoadFlowContextValue } from "./context";
import { LoadFlowLegend, TraceSwitch } from "./LoadFlowLegend";
import {
  ColumnNodeView,
  DriverNodeView,
  OffPathNodeView,
  OutsideNodeView,
  TrafficNodeView,
  type ColumnFlowNode,
  type LfFlowNode,
  type OffPathFlowNode,
} from "./LoadFlowNodes";
import { TrafficLink, type TrafficFlowEdge } from "./TrafficLink";

const nodeTypes: NodeTypes = {
  lfDriver: DriverNodeView,
  lfResource: TrafficNodeView,
  lfOutside: OutsideNodeView,
  lfOffPath: OffPathNodeView,
  lfColumn: ColumnNodeView,
};
const edgeTypes: EdgeTypes = { traffic: TrafficLink };

/** Room above the flow for the column titles. */
export const COLUMN_HEAD = 34;
/** Room between the flow and the "not on a traffic path" box under it. */
export const OFF_PATH_GAP = 56;
const TYPE = { driver: "lfDriver", resource: "lfResource", outside: "lfOutside" } as const;

/** Where the "not on a traffic path" box sits, under the flow. */
export function offPathBox(model: LoadFlowModel): { x: number; y: number; width: number } {
  return { x: 0, y: model.height + OFF_PATH_GAP, width: Math.max(560, model.width) };
}

function ariaLabel(
  n: LoadFlowModel["nodes"][number],
  parts: Map<string, Part[]>,
  play: Play | null,
): string {
  if (n.kind === "driver")
    return `Entry ${n.label}, ${count(n.driver?.per_second ?? 0)} per second. Enter traces its path.`;
  if (n.kind === "outside") return `${n.label}, ${count(n.inbound)} per second leave the stack`;
  const util =
    n.utilisation !== null
      ? `, ${percent(n.utilisation)} ${play?.at == null ? "at peak" : "now"}`
      : ", no capacity figure";
  const rank = n.rank === 1 ? ", full first" : n.rank ? `, bottleneck rank ${String(n.rank)}` : "";
  const scaled = play?.at == null ? peakWords(parts.get(n.id)) : "";
  const rack = shownRack(parts.get(n.id) ?? [], play);
  const scales = rack ? `. ${rackWords(rack)}` : "";
  return `${n.label}, ${percent(n.share)} of traffic, ${count(n.inbound)} per second${util}${scaled ? `, ${scaled}` : ""}${rank}${scales}`;
}

export interface LoadFlowCanvasProps {
  model: LoadFlowModel;
  view: GraphView;
  peakFactor: number;
  parts: Map<string, Part[]>;
  play: Play | null;
  selected: string | null;
  onSelect: (address: string | null) => void;
  onOpen: () => void;
}

/**
 * The load flow on its own canvas: entries on the left, the services the load definition
 * names in the middle, outputs on the right, with a legend that explains it and picks a
 * driver to trace. Arrow keys move between nodes; Enter on an entry traces its path, on a
 * resource opens the inspector; Escape clears both.
 */
export function LoadFlowCanvas({
  model,
  view,
  peakFactor,
  parts,
  play,
  selected,
  onSelect,
  onOpen,
}: LoadFlowCanvasProps) {
  const wrapper = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const pin = pinned !== null && model.drivers.includes(pinned) ? pinned : null;
  const traced = hovered ?? pin;
  const animate = !reducedMotion();

  const byId = useMemo(() => new Map(model.nodes.map((n) => [n.id, n])), [model.nodes]);
  const onTrace = useMemo(() => traceOf(model, traced), [model, traced]);
  const labelled = useMemo(() => labelledLinks(model, traced), [model, traced]);
  const range = useMemo(() => {
    const rates = model.links.filter((l) => l.kind === "requests").map((l) => l.per_second);
    const max = Math.max(0, ...rates);
    return { max, min: Math.min(max, ...rates) };
  }, [model.links]);

  const resources = useMemo(() => new Map(view.resources.map((r) => [r.address, r])), [view]);
  const box = offPathBox(model);
  const nodes = useMemo(() => {
    const out: (LfFlowNode | OffPathFlowNode | ColumnFlowNode)[] = model.columns.map((c) => ({
      id: `lf-column-${String(c.index)}`,
      type: "lfColumn" as const,
      position: { x: c.x, y: -COLUMN_HEAD },
      data: { title: c.title, width: LF_COLUMN_WIDTH },
      selectable: false,
      focusable: false,
      draggable: false,
    }));
    out.push(
      ...model.nodes.map((n): LfFlowNode => ({
        id: n.id,
        type: TYPE[n.kind],
        position: { x: n.x, y: n.y },
        width: n.width,
        height: n.height,
        data: { node: n },
        selected: n.id === selected,
        selectable: n.kind === "resource",
        focusable: true,
        draggable: false,
        ariaLabel: ariaLabel(n, parts, play),
      })),
    );
    if (model.offPath.length)
      out.push({
        id: "lf-offpath",
        type: "lfOffPath",
        position: { x: box.x, y: box.y },
        data: {
          width: box.width,
          entries: model.offPath.map((address) => {
            const r = resources.get(address);
            return {
              address,
              label: r?.label ?? address,
              type: r?.type ?? "",
              free: r?.free ?? false,
            };
          }),
        },
        selectable: false,
        focusable: false,
        draggable: false,
      });
    return out;
  }, [model, selected, resources, box.x, box.y, box.width, parts, play]);

  const edges = useMemo<TrafficFlowEdge[]>(
    () =>
      model.links.map((l) => ({
        id: l.id,
        source: l.source,
        target: l.target,
        type: "traffic",
        data: { link: l, max: range.max, min: range.min },
        focusable: false,
        selectable: false,
      })),
    [model.links, range],
  );

  // Flow marks run along the traced links; GSAP does nothing under reduced motion.
  useGsap(wrapper, () => {
    const marks = gsap.utils.toArray<SVGElement>(".lf-flow");
    if (marks.length === 0) return; // no traffic, or no driver is traced
    gsap.to(marks, {
      strokeDashoffset: -32,
      duration: 1.1,
      ease: "none",
      repeat: -1,
    });
  }, [traced, model]);

  const toggleDriver = useCallback((driver: string) => {
    setHovered(null);
    setPinned((p) => (p === driver ? null : driver));
  }, []);

  const ctx: LoadFlowContextValue = useMemo(
    () => ({
      nodes: byId,
      traced,
      onTrace,
      labelled,
      maxShare: Math.max(0, ...model.nodes.map((n) => n.share)),
      peakFactor,
      parts,
      play,
      animate,
      hoverDriver: setHovered,
      toggleDriver,
      selectResource: (address) => {
        onSelect(address);
      },
    }),
    [
      byId,
      traced,
      onTrace,
      labelled,
      model.nodes,
      peakFactor,
      parts,
      play,
      animate,
      toggleDriver,
      onSelect,
    ],
  );

  const focusNode = (id: string) => {
    wrapper.current
      ?.querySelector<HTMLElement>(`.react-flow__node[data-id="${CSS.escape(id)}"]`)
      ?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("input, select, textarea, button")) return;
    const dir = ARROW_DIRECTION[e.key];
    const current = focused ?? selected;
    if (dir) {
      e.preventDefault();
      e.stopPropagation();
      const boxes = model.nodes.map((n) => ({
        id: n.id,
        x: n.x,
        y: n.y,
        width: n.width,
        height: n.height,
      }));
      const next = nextInDirection(current, boxes, dir);
      if (!next) return;
      setFocused(next);
      const n = byId.get(next);
      onSelect(n?.kind === "resource" ? next : null);
      focusNode(next);
      return;
    }
    const n = current ? byId.get(current) : undefined;
    if ((e.key === "Enter" || e.key === " ") && n?.kind === "driver") {
      e.preventDefault();
      toggleDriver(n.label);
    } else if (e.key === "Enter" && n?.kind === "resource") {
      e.preventDefault();
      onOpen();
    } else if (e.key === "Escape") {
      setPinned(null);
      setHovered(null);
      onSelect(null);
    }
  };

  const onNodeClick: NodeMouseHandler = (_e, node) => {
    setFocused(node.id);
    if (node.id.startsWith(DRIVER_PREFIX)) {
      toggleDriver(node.id.slice(DRIVER_PREFIX.length));
      return;
    }
    if (node.type === "lfResource") onSelect(node.id);
  };

  return (
    <LoadFlowContext.Provider value={ctx}>
      <div
        ref={wrapper}
        className="absolute inset-0"
        onKeyDownCapture={onKeyDown}
        onFocusCapture={(e) => {
          const id = (e.target as HTMLElement).closest<HTMLElement>(".react-flow__node")?.dataset
            .id;
          if (id && byId.has(id)) setFocused(id);
        }}
      >
        {model.nodes.length === 0 ? (
          <div className="absolute inset-0 grid place-items-center p-6">
            <div className="max-w-[420px] rounded-node border border-line-2 bg-surface px-5 py-4 text-center shadow-[var(--shadow-1)]">
              <p className="text-[13px] font-semibold text-ink">No traffic to draw yet</p>
              <p className="mt-1 text-caption text-ink-2">
                The load definition routes no requests to resources in this scan. Add actions and
                relations to the project&apos;s load definition to see where traffic enters, which
                services it passes through and where it ends.
              </p>
            </div>
          </div>
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodeClick={onNodeClick}
            onPaneClick={() => {
              onSelect(null);
            }}
            nodesDraggable={false}
            nodesConnectable={false}
            edgesFocusable={false}
            elevateEdgesOnSelect={false}
            elementsSelectable
            minZoom={0.2}
            maxZoom={2.5}
            aria-label="Load flow"
          />
        )}
        <div className="pointer-events-none absolute top-14 left-3 z-10 max-sm:top-[100px] max-sm:right-3">
          <div className="pointer-events-auto max-sm:overflow-x-auto max-sm:pb-1">
            <TraceSwitch
              drivers={model.drivers}
              traced={pin}
              onTrace={(d) => {
                setHovered(null);
                setPinned(d);
              }}
            />
          </div>
        </div>
        <div className="pointer-events-none absolute inset-x-3 bottom-3 z-10 flex items-end">
          <div className="pointer-events-auto max-w-[min(680px,100%)] rounded-control border border-line bg-surface px-3 py-1.5 shadow-[var(--shadow-1)]">
            <LoadFlowLegend
              peakFactor={peakFactor}
              scales={parts.size > 0}
              now={play?.at != null}
            />
          </div>
        </div>
      </div>
    </LoadFlowContext.Provider>
  );
}
