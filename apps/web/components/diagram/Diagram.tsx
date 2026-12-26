"use client";

import "@xyflow/react/dist/base.css";
import {
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type NodeMouseHandler,
  type NodeTypes,
  type EdgeTypes,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { OverTimeView } from "@/components/overtime/OverTimeView";
import type { Evaluation, GraphView, LoadProfile } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { absoluteRects } from "@/lib/diagram/elk";
import type { Rect } from "@/lib/diagram/hull";
import { placeLabels } from "@/lib/diagram/labels";
import { presentNodes } from "@/lib/diagram/present";
import { layout } from "@/lib/diagram/layout";
import { toFlow } from "@/lib/diagram/toFlow";
import { buildLoadFlow, flowAt } from "@/lib/diagram/loadflow";
import type { EdgeRoutes, FlowEdge, FlowNode, GraphMode, ViewMode } from "@/lib/diagram/types";
import { useViewMode } from "@/lib/diagram/viewMode";
import { PlayADay, TimeBar } from "@/components/scaling/TimeBar";
import type { Play } from "@/components/scaling/usePlay";
import { newProfile } from "@/lib/overtime";
import { loadAt, partsOf } from "@/lib/scaling";
import { reducedMotion } from "@/lib/motion";
import { styleFor } from "@/lib/lenses";
import { widest, type LensId, type LensStyles } from "@/lib/lenses/types";
import { ChipNodeView } from "./ChipNode";
import { DiagramContext, type DiagramContextValue } from "./context";
import { DiagramControls } from "./DiagramControls";
import { DiagramSearch } from "./DiagramSearch";
import { ExternalNodeView } from "./ExternalNode";
import { FlatTable } from "./FlatTable";
import { RequestsView } from "./RequestsView";
import { GroupNodeView } from "./GroupNode";
import { HullLayer } from "./HullLayer";
import { LoadEdge } from "./LoadEdge";
import { COLUMN_HEAD, LoadFlowCanvas, offPathBox } from "./loadflow/LoadFlowCanvas";
import { ResourceNodeView } from "./ResourceNode";
import { useDiagramKeys } from "./useDiagramKeys";
import { ViewSwitch } from "./ViewSwitch";

const nodeTypes: NodeTypes = {
  resource: ResourceNodeView,
  derived: ResourceNodeView,
  group: GroupNodeView,
  chip: ChipNodeView,
  external: ExternalNodeView,
};
const edgeTypes: EdgeTypes = { load: LoadEdge };

/**
 * The lowest zoom the diagram opens at: names and meters stay readable. A stack too big to
 * fit at this zoom opens at its top left and can be panned; Fit still shows all of it.
 */
export const READABLE_ZOOM = 0.8;
/** Room the floating tool row (top) and legend (bottom) take over the canvas. */
const INSET = { top: 56, bottom: 52, side: 16 };
/** More room the load flow's trace row (top) and key (bottom) take. */
const LOAD_FLOW_INSET = { top: 40, bottom: 56 };

const SELECTABLE = new Set<string | undefined>(["resource", "derived", "external"]);

export interface DiagramProps {
  view: GraphView;
  evaluation: Evaluation;
  lenses: LensId[];
  selected: string | null;
  onSelect: (address: string | null) => void;
  /** Called on Enter: move focus to the inspector. */
  onOpen: () => void;
  deltas: DiagramContextValue["deltas"];
  /** Extra controls after the view switch (for example Combine). */
  toolbar?: ReactNode;
  /** Floating at the canvas foot: the legend. */
  footer?: ReactNode;
  /** Whose view choice to remember. */
  userId?: string | null;
  /** The scenario's own shape of the load over time, and how to change it. */
  profile?: LoadProfile | null;
  onProfile?: (p: LoadProfile | null) => void;
  /** The moment of the played load that every view shows. */
  play?: Play | null;
}

/** The viewport that shows the whole box, or its top left at a readable zoom. */
export function initialViewport(
  box: { x: number; y: number; width: number; height: number },
  canvas: { width: number; height: number },
  min = READABLE_ZOOM,
): { x: number; y: number; zoom: number } {
  const availW = Math.max(1, canvas.width - INSET.side * 2);
  const availH = Math.max(1, canvas.height - INSET.top - INSET.bottom);
  const fit = Math.min(availW / box.width, availH / box.height, 1);
  const zoom = Math.max(fit, min);
  const w = box.width * zoom;
  const h = box.height * zoom;
  const x = w <= availW ? INSET.side + (availW - w) / 2 : INSET.side;
  const y = h <= availH ? INSET.top + (availH - h) / 2 : INSET.top;
  return { x: x - box.x * zoom, y: y - box.y * zoom, zoom };
}

function bounds(rects: Iterable<Rect>): { x: number; y: number; width: number; height: number } {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const r of rects) {
    x0 = Math.min(x0, r.x);
    y0 = Math.min(y0, r.y);
    x1 = Math.max(x1, r.x + r.width);
    y1 = Math.max(y1, r.y + r.height);
  }
  return Number.isFinite(x0)
    ? { x: x0, y: y0, width: x1 - x0, height: y1 - y0 }
    : { x: 0, y: 0, width: 1, height: 1 };
}

/** Most edge labels on the canvas at once; the busiest edges keep theirs. */
const MAX_LABELS = 8;

/**
 * The labels worth printing: one per run of equal labels that share a source or a target
 * ("333 push/s each"), and only the busiest few, so the canvas stays readable. The inspector
 * has every figure.
 */
export function edgeLabels(edges: FlowEdge[], styles: LensStyles): Map<string, string> {
  const all = edges
    .map((e) => {
      const ids = e.data?.graphEdgeIds ?? [e.id];
      const s = widest(ids.flatMap((id) => styles.edges[id] ?? []));
      return s.label && !s.faded ? { e, text: s.label, width: s.width ?? 0 } : null;
    })
    .filter((l): l is { e: FlowEdge; text: string; width: number } => l !== null);
  const groups = new Map<string, typeof all>();
  for (const l of all) {
    const bySource = all.filter((o) => o.text === l.text && o.e.source === l.e.source);
    const byTarget = all.filter((o) => o.text === l.text && o.e.target === l.e.target);
    const run = bySource.length >= byTarget.length ? bySource : byTarget;
    const key = run
      .map((o) => o.e.id)
      .sort()
      .join("|");
    if (!groups.has(key)) groups.set(key, run);
  }
  const picked = new Map<string, { text: string; width: number }>();
  const seen = new Set<string>();
  for (const run of groups.values()) {
    const head = run[0];
    if (!head || run.some((o) => seen.has(o.e.id))) continue;
    run.forEach((o) => seen.add(o.e.id));
    picked.set(head.e.id, {
      text: run.length > 1 ? `${head.text} each` : head.text,
      width: head.width,
    });
  }
  return new Map(
    [...picked.entries()]
      .sort((a, b) => b[1].width - a[1].width)
      .slice(0, MAX_LABELS)
      .map(([id, v]) => [id, v.text]),
  );
}

interface Laid {
  mode: GraphMode;
  nodes: FlowNode[];
  routes: EdgeRoutes;
}

/** Views that list instead of drawing on the canvas: no fit, fold or canvas keys. */
const LISTS: ReadonlySet<ViewMode> = new Set<ViewMode>(["overtime", "requests", "flat"]);

function DiagramInner({
  view,
  evaluation,
  lenses,
  selected,
  onSelect,
  onOpen,
  deltas,
  toolbar,
  footer,
  userId,
  profile = null,
  onProfile,
  play = null,
}: DiagramProps) {
  const flowApi = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useViewMode(userId);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [expandedFree, setExpandedFree] = useState<Set<string>>(new Set());
  const [laid, setLaid] = useState<Laid | null>(null);
  const costs = evaluation.estimate.resources;
  const flowCosts = useMemo(
    () => Object.fromEntries(Object.entries(costs).map(([k, v]) => [k, v.monthly])),
    [costs],
  );
  const parts = useMemo(
    () => partsOf(evaluation.scaling, evaluation.timeline, evaluation.load),
    [evaluation.scaling, evaluation.timeline, evaluation.load],
  );
  // Which parts scale follows from the code, so an edit to the load leaves the layout alone.
  const scalingKey = [...parts.keys()].sort().join("|");
  const scaling = useMemo(() => new Set(scalingKey ? scalingKey.split("|") : []), [scalingKey]);
  // Something scales and has load, and no load over time says when.
  const canPlay =
    !evaluation.timeline && onProfile && scaling.size > 0 && evaluation.load.hops.length > 0;
  const at = play?.at ?? null;
  const timeline = play?.timeline ?? null;
  /** The evaluation as it is at the chosen moment. */
  const shown = useMemo(
    () =>
      at === null || !timeline
        ? evaluation
        : { ...evaluation, load: loadAt(evaluation.load, timeline, at) },
    [evaluation, timeline, at],
  );
  const graphMode: GraphMode = mode === "flow" ? "flow" : "network";
  // The layout depends on the stack's shape only, never on the estimate: an edit to a driver
  // keeps every node where it is and the viewport where the person left it.
  const flow = useMemo(
    () => toFlow(view, collapsed, { expandedFree, scaling, containment: graphMode === "network" }),
    [view, collapsed, expandedFree, scaling, graphMode],
  );

  useEffect(() => {
    let live = true;
    layout(flow.nodes, flow.edges, graphMode).then(
      (out) => {
        if (live) setLaid({ mode: graphMode, ...out });
      },
      () => {
        if (live) setLaid({ mode: graphMode, nodes: flow.nodes, routes: {} });
      },
    );
    return () => {
      live = false;
    };
  }, [flow, graphMode]);

  const laidNodes = useMemo(() => laid?.nodes ?? [], [laid]);
  const routes = useMemo(() => laid?.routes ?? {}, [laid]);
  const graphRects = useMemo(() => absoluteRects(laidNodes), [laidNodes]);
  const restFlow = useMemo(
    () => (mode === "loadflow" ? buildLoadFlow(view, evaluation.load, scaling) : null),
    [mode, view, evaluation.load, scaling],
  );
  const loadFlow = useMemo(
    () =>
      restFlow && timeline && at !== null
        ? flowAt(restFlow, buildLoadFlow(view, shown.load, scaling), timeline.profile.peak)
        : restFlow,
    [restFlow, timeline, at, view, shown.load, scaling],
  );
  const flowRects = useMemo(() => {
    const out = new Map<string, Rect>();
    if (!loadFlow) return out;
    if (loadFlow.columns.length)
      out.set("lf-columns", { x: 0, y: -COLUMN_HEAD, width: loadFlow.width, height: 1 });
    for (const n of loadFlow.nodes)
      out.set(n.id, { x: n.x, y: n.y, width: n.width, height: n.height });
    if (loadFlow.offPath.length) out.set("lf-offpath", { ...offPathBox(loadFlow), height: 72 });
    return out;
  }, [loadFlow]);
  const rects = mode === "loadflow" ? flowRects : graphRects;

  const fitTo = useCallback(
    (min: number, duration: number) => {
      const el = wrapper.current;
      if (!el || !rects.size) return;
      // The load flow has a trace row under the tools and a taller key at the foot.
      const extra = mode === "loadflow" ? { ...LOAD_FLOW_INSET } : { top: 0, bottom: 0 };
      // On a phone the trace row stands lower and wraps, so the flow starts under where it ends.
      const row = mode === "loadflow" ? el.querySelector("[data-trace-row]") : null;
      if (row) {
        const end = row.getBoundingClientRect().bottom - el.getBoundingClientRect().top;
        extra.top = Math.max(extra.top, end + 8 - INSET.top);
      }
      const vp = initialViewport(
        bounds(rects.values()),
        {
          width: el.clientWidth,
          height: el.clientHeight - extra.top - extra.bottom,
        },
        min,
      );
      void flowApi.setViewport({ ...vp, y: vp.y + extra.top }, { duration });
    },
    [rects, flowApi, mode],
  );

  // Open at a readable zoom: the whole stack when it fits, else its top left.
  const fittedFor = useRef<Laid | null>(null);
  useEffect(() => {
    if (!laid || LISTS.has(mode) || mode === "loadflow" || fittedFor.current === laid) return;
    fittedFor.current = laid;
    requestAnimationFrame(() => {
      fitTo(READABLE_ZOOM, 0);
    });
  }, [laid, mode, fitTo]);
  // The load flow fits when it opens and when the scan changes, not on every driver edit.
  const flowFittedFor = useRef<string | null>(null);
  useEffect(() => {
    if (mode !== "loadflow") {
      flowFittedFor.current = null;
      return;
    }
    if (!flowRects.size || flowFittedFor.current === view.scan_id) return;
    flowFittedFor.current = view.scan_id;
    requestAnimationFrame(() => {
      fitTo(0.45, 0);
    });
  }, [mode, flowRects, view.scan_id, fitTo]);

  const styles = useMemo(() => styleFor(lenses, shown, view), [lenses, shown, view]);

  const shownLabels = useMemo(() => edgeLabels(flow.edges, styles), [flow.edges, styles]);
  const labelAt = useMemo(() => {
    const labels = [...shownLabels.entries()].map(([edgeId, text]) => ({ edgeId, text }));
    const obstacles = laidNodes
      .filter((n) => n.type !== "group")
      .map((n) => rects.get(n.id))
      .filter((r): r is Rect => Boolean(r));
    return placeLabels(labels, routes, obstacles);
  }, [shownLabels, laidNodes, rects, routes]);

  const loadRes = shown.load.resources;
  const nodes = useMemo(
    () =>
      presentNodes(laidNodes, {
        selected,
        selectable: SELECTABLE,
        utilisation: (id) => loadRes[id]?.peak_utilisation,
        costs: flowCosts,
      }),
    [laidNodes, selected, loadRes, flowCosts],
  );

  const freeHidden = useMemo(
    () =>
      flow.nodes.reduce(
        (s, n) => s + (n.type === "chip" && n.data.kind === "free" ? n.data.count : 0),
        0,
      ),
    [flow.nodes],
  );

  const ctx: DiagramContextValue = useMemo(
    () => ({
      styles,
      lenses,
      costs,
      deltas,
      collapsed,
      routes,
      labelAt,
      labels: shownLabels,
      parts,
      play,
      securityGroupLabels: Object.fromEntries(
        view.security_groups.map((g) => [g.address, g.label]),
      ),
      toggleGroup: (id) => {
        setCollapsed((s) => {
          const n = new Set(s);
          if (n.has(id)) n.delete(id);
          else n.add(id);
          return n;
        });
      },
      expandChip: (id) => {
        setExpandedFree((s) => new Set(s).add(id));
      },
    }),
    [
      styles,
      lenses,
      costs,
      deltas,
      collapsed,
      routes,
      labelAt,
      shownLabels,
      parts,
      play,
      view.security_groups,
    ],
  );

  const { focusNode, onKeyDown } = useDiagramKeys({
    wrapper,
    nodes: laidNodes,
    rects,
    selectable: SELECTABLE,
    selected,
    onSelect,
    onOpen,
  });

  const jumpTo = useCallback(
    (id: string) => {
      onSelect(id);
      if (mode === "flat") {
        requestAnimationFrame(() => {
          const row = wrapper.current?.querySelector<HTMLElement>(
            `[data-flat-row="${CSS.escape(id)}"]`,
          );
          row?.scrollIntoView({ block: "nearest" });
          row?.focus();
        });
        return;
      }
      const r = rects.get(id);
      if (r)
        void flowApi.setCenter(r.x + r.width / 2, r.y + r.height / 2, {
          zoom: Math.max(1, flowApi.getZoom()),
          duration: 300,
        });
      // Selecting opens the inspector, and React Flow hides nodes while it measures them again
      // for the narrower canvas; a hidden node cannot take focus, so try for a few frames.
      let frames = 30;
      const tryFocus = () => {
        if (focusNode(id) || --frames <= 0) return;
        requestAnimationFrame(tryFocus);
      };
      requestAnimationFrame(tryFocus);
    },
    [onSelect, rects, flowApi, focusNode, mode],
  );

  const onNodeClick: NodeMouseHandler = (_e, node) => {
    if (SELECTABLE.has(node.type)) onSelect(node.id);
  };

  const nameOf = useCallback(
    (address: string) =>
      view.resources.find((r) => r.address === address)?.label ?? address.replace(/^.*[./]/, ""),
    [view.resources],
  );

  // A change that happens outside the window would not be seen, so the map moves to it.
  const lookedAt = useRef<number | null>(null);
  useEffect(() => {
    if (!play || at === null || lookedAt.current === at || LISTS.has(mode)) return;
    lookedAt.current = at;
    const el = wrapper.current;
    const told = play.stops.find((s) => s.at === at)?.told ?? [];
    const places = told.flatMap((t) => {
      const r = rects.get(t.track.members[0] ?? t.track.address);
      return r ? [r] : [];
    });
    if (!el || !places.length) return;
    const { x, y, zoom } = flowApi.getViewport();
    const seen = places.some(
      (r) =>
        r.x * zoom + x >= 0 &&
        r.y * zoom + y >= INSET.top &&
        (r.x + r.width) * zoom + x <= el.clientWidth &&
        (r.y + r.height) * zoom + y <= el.clientHeight - INSET.bottom,
    );
    const to = places[0];
    if (seen || !to) return;
    void flowApi.setCenter(to.x + to.width / 2, to.y + to.height / 2, {
      zoom,
      duration: reducedMotion() ? 0 : 320,
    });
  }, [play, at, mode, rects, flowApi]);

  const ready = laid?.mode === graphMode;
  return (
    <DiagramContext.Provider value={ctx}>
      <div className="flex h-full min-h-0 flex-col">
        <div
          ref={wrapper}
          onKeyDownCapture={LISTS.has(mode) || mode === "loadflow" ? undefined : onKeyDown}
          className={cn("canvas-grid relative min-h-0 flex-1", LISTS.has(mode) && "flex flex-col")}
          aria-label={
            mode === "overtime"
              ? "Load over time"
              : mode === "requests"
                ? "Requests, step by step"
                : mode === "flat"
                  ? "Resource list"
                  : mode === "loadflow"
                    ? "Load flow diagram. Arrow keys move between entries and resources, Enter on an entry traces its path, Enter on a resource opens the inspector, Escape clears both."
                    : "Infrastructure diagram. Arrow keys move between resources, Enter opens the inspector, Escape clears the selection."
          }
          role="region"
          data-view={mode}
        >
          <div
            data-testid="diagram-toolbar"
            className={cn(
              "pointer-events-none z-10 flex flex-wrap items-center gap-2",
              // Over the drawing, but above a list: a toolbar on two rows must not cover it.
              LISTS.has(mode) ? "relative mx-3 mt-3 mb-2" : "absolute inset-x-3 top-3",
            )}
          >
            <div className="pointer-events-auto flex min-w-0 flex-[1_1_0%] flex-wrap items-center gap-2">
              <DiagramSearch resources={view.resources} onFound={jumpTo} />
              <ViewSwitch value={mode} onChange={setMode} />
              {mode === "loadflow" || mode === "overtime" || mode === "requests" ? null : toolbar}
            </div>
            {LISTS.has(mode) ? null : (
              <div className="pointer-events-auto">
                <DiagramControls
                  anyCollapsed={collapsed.size > 0}
                  canFold={mode === "network"}
                  onToggleZones={() => {
                    const zones = flow.nodes
                      .filter((n) => n.type === "group" && n.data.kind === "zone")
                      .map((n) => n.id);
                    setCollapsed((s) => (s.size ? new Set() : new Set(zones)));
                  }}
                  onFit={() => {
                    fitTo(0.1, 250);
                  }}
                />
              </div>
            )}
          </div>
          {footer && mode !== "loadflow" && mode !== "requests" && mode !== "overtime" ? (
            <div className="pointer-events-none absolute inset-x-3 bottom-3 z-10 flex items-end gap-3">
              <div className="pointer-events-auto rounded-control border border-line bg-surface px-3 py-1.5 shadow-[var(--shadow-1)]">
                {footer}
              </div>
              <span className="flex-1" />
              {freeHidden && mode !== "flat" ? (
                <span className="mb-5 rounded-chip bg-canvas px-1 text-right font-mono text-[10px] text-ink-3 max-sm:hidden">
                  {freeHidden} free resources hidden
                </span>
              ) : null}
            </div>
          ) : null}
          {mode === "loadflow" && loadFlow ? (
            <LoadFlowCanvas
              model={loadFlow}
              view={view}
              peakFactor={shown.load.peak_factor}
              parts={parts}
              play={play}
              selected={selected}
              onSelect={onSelect}
              onOpen={onOpen}
            />
          ) : mode === "overtime" ? (
            <OverTimeView
              evaluation={evaluation}
              profile={profile}
              onProfile={(p) => onProfile?.(p)}
              onSelect={onSelect}
              play={play}
              parts={parts}
              name={nameOf}
            />
          ) : mode === "requests" ? (
            <RequestsView view={view} evaluation={evaluation} onSelect={onSelect} />
          ) : mode === "flat" ? (
            <FlatTable
              view={view}
              evaluation={shown}
              lenses={lenses}
              styles={styles}
              parts={parts}
              play={play}
              selected={selected}
              onSelect={onSelect}
            />
          ) : (
            <>
              {ready ? null : (
                <p
                  role="status"
                  className="absolute inset-0 grid place-items-center text-caption text-ink-3"
                >
                  Laying out the diagram
                </p>
              )}
              <ReactFlow
                nodes={nodes}
                edges={flow.edges}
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
                className={cn(ready ? "" : "opacity-0")}
              >
                {mode === "network" ? (
                  <HullLayer groups={view.security_groups} rects={rects} />
                ) : null}
              </ReactFlow>
            </>
          )}
        </div>
        {play && mode !== "overtime" && mode !== "requests" ? (
          <TimeBar play={play} name={nameOf} />
        ) : null}
        {canPlay && !LISTS.has(mode) ? (
          <PlayADay
            parts={evaluation.scaling?.length ?? 0}
            onPlay={() => {
              onProfile(newProfile("day"));
            }}
          />
        ) : null}
      </div>
    </DiagramContext.Provider>
  );
}

/** The infrastructure diagram: nested groups, hulls, lens styling and keyboard navigation. */
export function Diagram(props: DiagramProps) {
  return (
    <ReactFlowProvider>
      <DiagramInner {...props} />
    </ReactFlowProvider>
  );
}
