"use client";

import "@xyflow/react/dist/base.css";
import {
  BaseEdge,
  EdgeLabelRenderer,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getSmoothStepPath,
  useReactFlow,
  type EdgeProps,
  type EdgeTypes,
  type NodeProps,
  type NodeTypes,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { edgeLabels, initialViewport } from "@/components/diagram/Diagram";
import { DiagramControls } from "@/components/diagram/DiagramControls";
import { ExternalNodeView } from "@/components/diagram/ExternalNode";
import { useDiagramKeys } from "@/components/diagram/useDiagramKeys";
import { Mark } from "@/components/history/parts";
import { Rack } from "@/components/scaling/Rack";
import type { GraphView, ScalingChange } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { absoluteRects } from "@/lib/diagram/elk";
import type { Rect } from "@/lib/diagram/hull";
import { arrowHead, placeLabels, roundedPath } from "@/lib/diagram/labels";
import { layout } from "@/lib/diagram/layout";
import { toFlow } from "@/lib/diagram/toFlow";
import {
  nodeSize,
  type ChipNode,
  type EdgeRoutes,
  type FlowEdge,
  type FlowNode,
  type GroupNode,
  type ResourceNode,
} from "@/lib/diagram/types";
import { band, pct } from "@/lib/history/load";
import { providerLabel } from "@/lib/providers";
import { delta, dollars } from "@/lib/history/format";
import { comparedOf, countText } from "@/lib/scaling";
import {
  CanvasProvider,
  useCanvas,
  type CanvasContext,
  type EdgeFace,
  type NodeFace,
} from "./context";

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

function ResourceFace({ id, data }: NodeProps<ResourceNode>) {
  const { faces } = useCanvas();
  const f = faces[id];
  const label = data.resource.label;
  const handles = (
    <>
      <Handle type="target" position={Position.Top} className={HANDLE} isConnectable={false} />
      <Handle type="source" position={Position.Bottom} className={HANDLE} isConnectable={false} />
    </>
  );
  if (!f) return <div className="hx-node same">{handles}</div>;
  if (f.mode === "load") {
    const l = f.limit;
    const over = l !== null && pct(l.used) > 100;
    return (
      <div
        className={cn(
          "hx-node",
          l ? band(l.used) : "idle",
          over && "over",
          f.fixes.length > 0 && "mended",
        )}
      >
        {handles}
        <span className="t">
          <span>{label}</span>
          {l ? <span className={cn("hx-num", `t-${band(l.used)}`)}>{pct(l.used)}%</span> : null}
        </span>
        {l ? (
          <>
            <span className="gauge">
              <i
                className={`fill-${band(l.used)}`}
                style={{ width: `${String(Math.min(100, pct(l.used)))}%` }}
              />
            </span>
            <span className="q">
              {f.was && pct(f.was.used) !== pct(l.used) ? `was ${String(pct(f.was.used))}%, ` : ""}
              {l.title}
            </span>
          </>
        ) : (
          <span className="q">limit not known</span>
        )}
        {f.fixes.length ? (
          <span className="hx-bullets">
            {f.fixes.map((n) => (
              <b key={n} className="hx-bullet">
                {n}
              </b>
            ))}
          </span>
        ) : null}
        {over ? <span className="hx-over">over its limit</span> : null}
      </div>
    );
  }
  const d = f.before_usd === null || f.after_usd === null ? null : f.after_usd - f.before_usd;
  const diff = f.kind === "add" ? f.after_usd : f.kind === "remove" ? -(f.before_usd ?? 0) : d;
  const showsWas = f.both && f.inBefore && f.kind !== "same";
  return (
    <div className={cn("hx-node", f.both ? f.kind : "plain", f.scaling && "racked")}>
      {handles}
      {f.both && f.kind !== "same" ? <Mark kind={f.kind} hidden /> : null}
      <span className="t">
        <span>{label}</span>
      </span>
      <span className="m">
        <span>
          {showsWas && diff !== 0 ? (
            <s>{f.before_usd === null ? "?" : dollars(f.before_usd)}</s>
          ) : null}
          {f.inAfter || !f.both ? dollars(f.inAfter ? f.after_usd : f.before_usd) : ""}
        </span>
        {f.both && diff ? (
          <span className={cn("hx-d", delta(diff).tone)}>{delta(diff).text}</span>
        ) : null}
      </span>
      {f.scaling ? <Racked change={f.scaling} f={f} label={label} /> : null}
    </div>
  );
}

/** How the part scales on the side that is shown; with both, the bound that moved. */
function Racked({ change, f, label }: { change: ScalingChange; f: NodeFace; label: string }) {
  const { before, after, each } = comparedOf(change.before ?? null, change.after ?? null);
  const rack = f.both ? (after ?? before) : f.inAfter ? after : before;
  if (!rack) return null;
  const bound = (r: typeof rack | null) => (r?.high == null ? null : countText(r.high));
  const was = bound(before);
  const now = bound(after);
  return (
    <span className="r" title={change.text}>
      <Rack
        rack={rack}
        each={each}
        label={label}
        className={cn(!after && f.both && "opacity-50")}
      />
      <span>
        {f.both && was && now && was !== now ? (
          <>
            <s>{was}</s>
            {now}
          </>
        ) : (
          (bound(rack) ?? `${countText(rack.low)}+`)
        )}
      </span>
    </span>
  );
}

const FRAMES: Record<GroupNode["data"]["kind"], string> = {
  provider: "border-line-strong",
  region: "border-line-2",
  network: "border-line-2 bg-[color-mix(in_srgb,var(--surface)_35%,transparent)]",
  zone: "border-dashed border-line-strong/90",
  subnet: "border-line",
};

function FrameFace({ data }: NodeProps<GroupNode>) {
  const { deployments } = useCanvas();
  const top = data.kind === "provider";
  const main = top ? providerLabel(data.key) : data.label;
  const parts = top ? deployments[data.key] : undefined;
  return (
    <div className={cn("relative h-full w-full rounded-[12px] border", FRAMES[data.kind])}>
      <span
        className={cn(
          "absolute -top-[9px] left-3 bg-canvas px-1.5 font-mono text-[11px] leading-4 font-medium whitespace-nowrap",
          top ? "text-ink" : "text-ink-3",
        )}
      >
        {main}
        {parts ? <span className="font-normal text-ink-3">{`: ${parts}`}</span> : null}
      </span>
    </div>
  );
}

function ChipFace({ data }: NodeProps<ChipNode>) {
  return (
    <div className="flex h-7 w-[120px] items-center justify-center rounded-[6px] border border-line bg-surface text-[11.5px] text-ink-3">
      <Handle type="target" position={Position.Top} className={HANDLE} isConnectable={false} />
      {data.count} with no price
      <Handle type="source" position={Position.Bottom} className={HANDLE} isConnectable={false} />
    </div>
  );
}

function ChangeEdge(props: EdgeProps<FlowEdge>) {
  const { edges, routes, labelAt } = useCanvas();
  const e = edges[props.id];
  const route = routes[props.id];
  const [fallback, fx, fy] = getSmoothStepPath({ ...props, borderRadius: 8, offset: 16 });
  const path = route && route.length > 1 ? roundedPath(route, 7) : fallback;
  const head = route && route.length > 1 ? arrowHead(route, 6) : "";
  const at = route ? labelAt[props.id] : { x: fx, y: fy };
  const strong = e?.state === "added" || e?.hot;
  const color = e?.hot ? "var(--band-high)" : strong ? "var(--ink)" : "var(--line-strong)";
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        style={{
          stroke: color,
          strokeWidth: e?.width ?? 1.25,
          strokeLinecap: "round",
          strokeLinejoin: "round",
          strokeDasharray: e?.state === "removed" ? "3 5" : undefined,
          strokeOpacity: strong || e?.state === "removed" ? 0.95 : 0.6,
        }}
      />
      {head ? (
        <path d={head} aria-hidden style={{ fill: color, fillOpacity: 0.9, stroke: "none" }} />
      ) : null}
      {at && e?.label ? (
        <EdgeLabelRenderer>
          <span
            style={{
              transform: `translate(-50%, -50%) translate(${String(at.x)}px, ${String(at.y)}px)`,
            }}
            className="nodrag nopan pointer-events-none absolute rounded-[3px] border border-line bg-canvas px-1 font-mono text-[10px] leading-[14px] font-medium whitespace-nowrap text-ink-2"
          >
            {e.label}
          </span>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}

const nodeTypes: NodeTypes = {
  resource: ResourceFace,
  derived: ResourceFace,
  group: FrameFace,
  chip: ChipFace,
  external: ExternalNodeView,
};
const edgeTypes: EdgeTypes = { load: ChangeEdge };
const SELECTABLE = new Set<string | undefined>(["resource", "derived"]);

/** Zoom the canvas opens at when the whole system doesn't fit larger. */
const OPEN_ZOOM = 0.75;

interface Props {
  view: GraphView;
  faces: Record<string, NodeFace>;
  /** By graph edge id. */
  edgeFaces: Record<string, EdgeFace>;
  /** Resources to draw; the rest leave a gap, so nothing moves. */
  visible: (address: string) => boolean;
  edgeVisible: (id: string) => boolean;
  /** What a screen reader hears for a resource. */
  describe: (address: string) => string;
  onOpen: (address: string) => void;
  label: string;
  /** Deployments by cloud, printed on its frame. */
  deployments: Record<string, string>;
  /** The part to open on when the whole system doesn't fit. */
  focus: string | null;
}

/** Slides a view so that a point is in the middle, without going past the drawing's edges. */
export function centredOn(
  vp: { x: number; y: number; zoom: number },
  point: { x: number; y: number },
  box: { x: number; y: number; width: number; height: number },
  canvas: { width: number; height: number },
): { x: number; y: number; zoom: number } {
  const slide = (fit: number, at: number, from: number, size: number, room: number) => {
    if (size * vp.zoom <= room) return fit;
    const wanted = room / 2 - at * vp.zoom;
    const last = room - (from + size) * vp.zoom - 16;
    return Math.min(fit, Math.max(last, wanted));
  };
  return {
    x: slide(vp.x, point.x, box.x, box.width, canvas.width),
    y: slide(vp.y, point.y, box.y, box.height, canvas.height),
    zoom: vp.zoom,
  };
}

const NONE: ReadonlySet<string> = new Set();

function Canvas({
  view,
  faces,
  edgeFaces,
  visible,
  edgeVisible,
  describe,
  onOpen,
  label,
  deployments,
  focus,
}: Props) {
  const api = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [laid, setLaid] = useState<{ nodes: FlowNode[]; routes: EdgeRoutes } | null>(null);
  // One layout for both versions, so a part keeps its place whichever side is shown.
  const racked = useMemo(
    () => new Set(Object.keys(faces).filter((a) => faces[a]?.scaling)),
    // Which parts have a rack doesn't depend on the side that is shown.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [view],
  );
  const flow = useMemo(() => {
    const f = toFlow(view, NONE as Set<string>, { containment: true, scaling: racked });
    return {
      ...f,
      nodes: f.nodes.map((n): FlowNode =>
        n.type === "resource" || n.type === "derived"
          ? { ...n, data: { ...n.data, size: "standard" } }
          : n,
      ),
    };
  }, [view, racked]);
  useEffect(() => {
    let on = true;
    layout(flow.nodes, flow.edges, "network").then(
      (out) => {
        if (on) setLaid(out);
      },
      () => {
        if (on) setLaid({ nodes: flow.nodes, routes: {} });
      },
    );
    return () => {
      on = false;
    };
  }, [flow]);
  const rects = useMemo(() => absoluteRects(laid?.nodes ?? []), [laid]);

  const fit = useCallback(
    (min: number, duration: number) => {
      const el = wrapper.current;
      const all = [...rects.values()];
      if (!el || !all.length) return;
      const x = Math.min(...all.map((r) => r.x));
      const y = Math.min(...all.map((r) => r.y));
      const box = {
        x,
        y,
        width: Math.max(...all.map((r) => r.x + r.width)) - x,
        height: Math.max(...all.map((r) => r.y + r.height)) - y,
      };
      const room = { width: el.clientWidth, height: el.clientHeight };
      const vp = initialViewport(box, room, min);
      const at = focus ? rects.get(focus) : undefined;
      void api.setViewport(
        at ? centredOn(vp, { x: at.x + at.width / 2, y: at.y + at.height / 2 }, box, room) : vp,
        { duration },
      );
    },
    [rects, api, focus],
  );
  useEffect(() => {
    if (!laid) return;
    const frame = requestAnimationFrame(() => {
      fit(OPEN_ZOOM, 0);
    });
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [laid, fit]);

  const shown = useCallback(
    (n: FlowNode): boolean => {
      if (n.type === "resource" || n.type === "derived") return visible(n.id);
      return true;
    },
    [visible],
  );
  const nodes = useMemo(() => {
    const all = laid?.nodes ?? [];
    // A frame is drawn while something inside it is.
    const parents = new Map(all.map((n) => [n.id, n.parentId]));
    const used = new Set<string>();
    for (const n of all) {
      if (n.type === "group" || !shown(n)) continue;
      let p = n.parentId;
      while (p) {
        used.add(p);
        p = parents.get(p);
      }
    }
    return all.map((n): FlowNode => {
      const can = SELECTABLE.has(n.type);
      return {
        ...n,
        hidden: n.type === "group" ? !used.has(n.id) : !shown(n),
        selected: n.id === selected,
        selectable: can,
        focusable: can,
        draggable: false,
        ...(can ? { ariaLabel: describe(n.id) } : {}),
        ...(n.type === "group"
          ? {}
          : { measured: n.measured?.width && n.measured.height ? n.measured : nodeSize(n) }),
      };
    });
  }, [laid, shown, selected, describe]);

  const edges = useMemo(
    () =>
      flow.edges.map((e) => ({
        ...e,
        hidden: !(e.data?.graphEdgeIds ?? [e.id]).some(edgeVisible),
      })),
    [flow.edges, edgeVisible],
  );

  const ctx = useMemo((): CanvasContext => {
    const drawn: Record<string, EdgeFace> = {};
    for (const e of flow.edges) {
      const parts = (e.data?.graphEdgeIds ?? [e.id]).flatMap((id) => edgeFaces[id] ?? []);
      const top = [...parts].sort((a, b) => b.width - a.width)[0];
      if (top)
        drawn[e.id] = {
          ...top,
          state: parts.every((p) => p.state === top.state) ? top.state : "same",
          hot: parts.some((p) => p.hot),
        };
    }
    const labels = edgeLabels(
      flow.edges.filter((e) => (e.data?.graphEdgeIds ?? [e.id]).some(edgeVisible)),
      {
        nodes: {},
        edges: Object.fromEntries(
          // edgeLabels looks its styles up by graph edge.
          flow.edges.map((e) => [
            e.data?.graphEdgeIds[0] ?? e.id,
            { width: drawn[e.id]?.width ?? 1, label: drawn[e.id]?.label ?? undefined },
          ]),
        ),
      },
    );
    for (const [id, f] of Object.entries(drawn)) f.label = labels.get(id) ?? null;
    const obstacles = (laid?.nodes ?? [])
      .filter((n) => n.type !== "group")
      .map((n) => rects.get(n.id))
      .filter((r): r is Rect => Boolean(r));
    const routes = laid?.routes ?? {};
    return {
      faces,
      edges: drawn,
      routes,
      labelAt: placeLabels(
        [...labels].map(([edgeId, text]) => ({ edgeId, text })),
        routes,
        obstacles,
      ),
      deployments,
    };
  }, [flow.edges, edgeFaces, edgeVisible, faces, laid, rects, deployments]);

  const { onKeyDown } = useDiagramKeys({
    wrapper,
    nodes: (laid?.nodes ?? []).filter(shown),
    rects,
    selectable: SELECTABLE,
    selected,
    onSelect: setSelected,
    onOpen: () => {
      if (selected) onOpen(selected);
    },
  });

  return (
    <CanvasProvider value={ctx}>
      <div
        ref={wrapper}
        className="hx-canvas"
        role="region"
        aria-label={`${label}. Arrow keys move between resources, Enter opens one.`}
        onKeyDownCapture={onKeyDown}
      >
        <div className="absolute top-3 right-3 z-10">
          <DiagramControls
            anyCollapsed={false}
            canFold={false}
            onToggleZones={() => undefined}
            onFit={() => {
              fit(0.1, 250);
            }}
          />
        </div>
        {laid ? null : (
          <p
            role="status"
            className="absolute inset-0 grid place-items-center text-caption text-ink-3"
          >
            Laying out the diagram
          </p>
        )}
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodeClick={(_e, n) => {
            if (SELECTABLE.has(n.type)) onOpen(n.id);
          }}
          onNodesChange={() => undefined}
          onFocus={(e) => {
            const id = (e.target as HTMLElement).closest<HTMLElement>(".react-flow__node")?.dataset
              .id;
            if (id) setSelected(id);
          }}
          nodesDraggable={false}
          nodesConnectable={false}
          edgesFocusable={false}
          elevateEdgesOnSelect={false}
          zoomOnScroll={false}
          preventScrolling={false}
          minZoom={0.1}
          maxZoom={2.5}
          className={cn(laid ? "" : "opacity-0")}
        />
      </div>
    </CanvasProvider>
  );
}

/** Both versions of a system on the app's own diagram, for changes or for load. */
export function ChangeCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}
