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
import type { Evaluation, GraphView } from "@/lib/api/types";
import { absoluteRects } from "@/lib/diagram/elk";
import { layout } from "@/lib/diagram/layout";
import { toFlow } from "@/lib/diagram/toFlow";
import type { FlowNode } from "@/lib/diagram/types";
import { percent } from "@/lib/format";
import { styleFor } from "@/lib/lenses";
import type { LensId } from "@/lib/lenses/types";
import { ChipNodeView } from "./ChipNode";
import { DiagramContext, type DiagramContextValue } from "./context";
import { DiagramControls } from "./DiagramControls";
import { DiagramSearch } from "./DiagramSearch";
import { ExternalNodeView } from "./ExternalNode";
import { GroupNodeView } from "./GroupNode";
import { HullLayer } from "./HullLayer";
import { LoadEdge } from "./LoadEdge";
import { ResourceNodeView } from "./ResourceNode";
import { useDiagramKeys } from "./useDiagramKeys";

const nodeTypes: NodeTypes = {
  resource: ResourceNodeView,
  derived: ResourceNodeView,
  group: GroupNodeView,
  chip: ChipNodeView,
  external: ExternalNodeView,
};
const edgeTypes: EdgeTypes = { load: LoadEdge };
/** The lowest zoom the diagram opens at; a larger stack opens centred and can be panned. */
const INITIAL_MIN_ZOOM = 0.6;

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
  toolbar: ReactNode;
  /** Floating at the canvas foot: the legend. */
  footer?: ReactNode;
}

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
}: DiagramProps) {
  const flowApi = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [expandedFree, setExpandedFree] = useState<Set<string>>(new Set());
  const [laid, setLaid] = useState<FlowNode[] | null>(null);
  const costs = evaluation.estimate.resources;
  const flowCosts = useMemo(
    () => Object.fromEntries(Object.entries(costs).map(([k, v]) => [k, v.monthly])),
    [costs],
  );
  const flow = useMemo(
    () => toFlow(view, collapsed, { expandedFree, costs: flowCosts }),
    [view, collapsed, expandedFree, flowCosts],
  );

  useEffect(() => {
    let live = true;
    layout(flow.nodes, flow.edges).then(
      (nodes) => {
        if (live) setLaid(nodes);
      },
      () => {
        if (live) setLaid(flow.nodes);
      },
    );
    return () => {
      live = false;
    };
  }, [flow]);

  useEffect(() => {
    if (laid)
      requestAnimationFrame(() => {
        // Open at a zoom where names and meters stay readable; Fit shows the whole stack.
        void flowApi.fitView({ padding: 0.06, duration: 0, minZoom: INITIAL_MIN_ZOOM });
      });
  }, [laid, flowApi]);

  const styles = useMemo(() => styleFor(lenses, evaluation, view), [lenses, evaluation, view]);
  const rects = useMemo(() => absoluteRects(laid ?? []), [laid]);
  const nodes = useMemo(
    () =>
      (laid ?? []).map((n) => {
        const selectable = SELECTABLE.has(n.type);
        const u = evaluation.load.resources[n.id]?.peak_utilisation;
        const label =
          n.type === "resource" || n.type === "derived"
            ? n.data.resource.label
            : n.type === "external"
              ? n.data.external.label
              : undefined;
        return {
          ...n,
          selected: n.id === selected,
          selectable,
          focusable: selectable,
          draggable: false,
          ...(label
            ? {
                ariaLabel: `${label}${u !== undefined && u !== null ? `, ${percent(u)} at peak` : ""}`,
              }
            : {}),
        };
      }),
    [laid, selected, evaluation],
  );

  const ctx: DiagramContextValue = useMemo(
    () => ({
      styles,
      costs,
      deltas,
      collapsed,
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
    [styles, costs, deltas, collapsed, view.security_groups],
  );

  const { focusNode, onKeyDown } = useDiagramKeys({
    wrapper,
    nodes: laid ?? [],
    rects,
    selectable: SELECTABLE,
    selected,
    onSelect,
    onOpen,
  });

  const jumpTo = useCallback(
    (id: string) => {
      onSelect(id);
      const r = rects.get(id);
      if (r)
        void flowApi.setCenter(r.x + r.width / 2, r.y + r.height / 2, { zoom: 1.1, duration: 300 });
      // Selecting opens the inspector, and React Flow hides nodes while it measures them again
      // for the narrower canvas; a hidden node cannot take focus, so try for a few frames.
      let frames = 30;
      const tryFocus = () => {
        if (focusNode(id) || --frames <= 0) return;
        requestAnimationFrame(tryFocus);
      };
      requestAnimationFrame(tryFocus);
    },
    [onSelect, rects, flowApi, focusNode],
  );

  const onNodeClick: NodeMouseHandler = (_e, node) => {
    if (SELECTABLE.has(node.type)) onSelect(node.id);
  };

  return (
    <DiagramContext.Provider value={ctx}>
      <div className="flex h-full min-h-0 flex-col">
        <div
          ref={wrapper}
          onKeyDownCapture={onKeyDown}
          className="canvas-grid relative min-h-0 flex-1"
          aria-label="Infrastructure diagram. Arrow keys move between resources, Enter opens the inspector, Escape clears the selection."
          role="region"
        >
          <div className="pointer-events-none absolute inset-x-3 top-3 z-10 flex flex-wrap items-start gap-2">
            <div className="pointer-events-auto flex flex-wrap items-center gap-2">
              <DiagramSearch resources={view.resources} onFound={jumpTo} />
              {toolbar}
            </div>
            <span className="flex-1" />
            <div className="pointer-events-auto">
              <DiagramControls
                anyCollapsed={collapsed.size > 0}
                onToggleZones={() => {
                  const zones = flow.nodes
                    .filter((n) => n.type === "group" && n.data.kind === "zone")
                    .map((n) => n.id);
                  setCollapsed((s) => (s.size ? new Set() : new Set(zones)));
                }}
              />
            </div>
          </div>
          {footer ? (
            <div className="pointer-events-none absolute inset-x-3 bottom-3 z-10 flex items-end">
              <div className="pointer-events-auto rounded-control border border-line-2 bg-surface px-3 py-2 shadow-[var(--shadow-1)]">
                {footer}
              </div>
            </div>
          ) : null}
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
            elementsSelectable
            minZoom={0.2}
            maxZoom={2.5}
            className={laid ? "" : "opacity-0"}
          >
            <HullLayer groups={view.security_groups} rects={rects} />
          </ReactFlow>
        </div>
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
