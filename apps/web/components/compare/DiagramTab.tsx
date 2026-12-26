"use client";

import { useRouter } from "next/navigation";
import { useCallback, useMemo, useState } from "react";
import { Delta, Mark } from "@/components/history/parts";
import { Rack } from "@/components/scaling/Rack";
import { QueryState } from "@/components/ui/QueryState";
import { Tabs } from "@/components/ui/Tabs";
import { useDiagramChange } from "@/lib/api/hooks/history";
import type { Change, DiagramChange } from "@/lib/api/types";
import { delta, dollars, listed } from "@/lib/history/format";
import type { Rack as RackState } from "@/lib/scaling";
import type { Side } from "@/lib/history/sides";
import type { EdgeFace, NodeFace } from "./context";
import { ChangeCanvas } from "./ChangeCanvas";
import { kindOf, resourceDelta } from "./ResourcesTab";

type View = "before" | "both" | "after";

const LEGEND: RackState = {
  unit: "instances",
  ready: 2,
  starting: 0,
  draining: 0,
  waiting: 0,
  warm: 0,
  failed: 0,
  low: 1,
  high: 4,
  change: null,
};

/** Deployments by cloud, for the frames: "photos" on the Azure one. */
export function byCloud(d: DiagramChange): Record<string, string> {
  const names = new Map<string, Set<string>>();
  for (const r of d.resources) {
    const name = d.changes[r.address]?.deployment;
    if (name) names.set(r.provider, (names.get(r.provider) ?? new Set()).add(name));
  }
  return Object.fromEntries([...names].map(([k, v]) => [k, listed([...v])]));
}

/** Both versions on one diagram: every part keeps its place, so only real changes move. */
export function DiagramTab({
  base,
  projectId,
  change,
  from,
  to,
}: {
  base: string;
  projectId: string;
  change: Change;
  from: Side;
  to: Side;
}) {
  const diagram = useDiagramChange(projectId, from.ref, to.ref);
  const [view, setView] = useState<View>("both");
  return (
    <section className="sheet overflow-hidden" aria-label="Diagram of the change" data-settle>
      <div className="hx-tools">
        <Tabs
          idBase="hx-diagram"
          label="Which version to draw"
          items={[
            { id: "before", label: "Before" },
            { id: "both", label: "Both" },
            { id: "after", label: "After" },
          ]}
          value={view}
          onChange={setView}
        />
        <span className="text-caption text-ink-3">
          Same places in both, so only real changes move
        </span>
      </div>
      <div
        role="tabpanel"
        id={`hx-diagram-panel-${view}`}
        aria-labelledby={`hx-diagram-tab-${view}`}
      >
        <QueryState query={diagram} what="the diagram">
          {diagram.data ? (
            <Drawn base={base} change={change} diagram={diagram.data} view={view} />
          ) : null}
        </QueryState>
      </div>
      <div className="hx-key">
        <span>
          <Mark kind="add" hidden /> Added
        </span>
        <span>
          <Mark kind="change" hidden /> Changed
        </span>
        <span>
          <Mark kind="remove" hidden /> Removed
        </span>
        <span>
          <Mark kind="follow" hidden /> Knock-on
        </span>
        {(["load", "price", "priced"] as const)
          .filter((k) => change.steps.some((s) => s.kind === k))
          .map((k) => (
            <span key={k}>
              <Mark kind={k} hidden />{" "}
              {{ load: "Load", price: "Provider price", priced: "First price" }[k]}
            </span>
          ))}
        {change.scaling?.length ? (
          <span>
            <Rack rack={LEGEND} /> Scales differently, now up to this many
          </span>
        ) : null}
        <span>Red costs more, green costs less</span>
      </div>
    </section>
  );
}

function Drawn({
  base,
  change,
  diagram,
  view,
}: {
  base: string;
  change: Change;
  diagram: DiagramChange;
  view: View;
}) {
  const router = useRouter();
  const kinds = useMemo(() => {
    const steps = new Map(change.steps.map((s) => [s.id, s]));
    return new Map(
      change.resources.map((r) => [
        r.address,
        kindOf(
          r,
          r.steps.flatMap((id) => steps.get(id) ?? []),
        ),
      ]),
    );
  }, [change]);
  const faces = useMemo(
    () =>
      Object.fromEntries(
        diagram.resources.map((r): [string, NodeFace] => {
          const c = diagram.changes[r.address];
          return [
            r.address,
            {
              mode: "change",
              kind: kinds.get(r.address) ?? kindOf({ status: c?.status ?? "same" }, []),
              before_usd: c?.before_usd ?? null,
              after_usd: c?.after_usd ?? null,
              inBefore: c?.status !== "added",
              inAfter: view === "before" ? false : c?.status !== "removed",
              both: view === "both",
              limit: null,
              was: null,
              fixes: [],
              scaling: change.scaling?.find((s) => s.address === r.address) ?? null,
            },
          ];
        }),
      ),
    [diagram, kinds, view, change.scaling],
  );
  const edgeFaces = useMemo(
    () =>
      Object.fromEntries(
        diagram.edges.map((e): [string, EdgeFace] => {
          const state = view === "both" ? (diagram.edge_changes[e.id] ?? "same") : "same";
          return [e.id, { state, width: state === "added" ? 2.5 : 1.25, hot: false, label: null }];
        }),
      ),
    [diagram, view],
  );
  const visible = useCallback(
    (a: string) => {
      const s = diagram.changes[a]?.status;
      return view === "both" || s !== (view === "before" ? "added" : "removed");
    },
    [diagram, view],
  );
  const edgeVisible = useCallback(
    (id: string) =>
      view === "both" || diagram.edge_changes[id] !== (view === "before" ? "added" : "removed"),
    [diagram, view],
  );
  const labels = useMemo(
    () => new Map(diagram.resources.map((r) => [r.address, r.label])),
    [diagram],
  );
  const describe = useCallback(
    (a: string) => {
      const c = diagram.changes[a];
      const f = faces[a];
      const said = {
        add: "added",
        remove: "removed",
        change: "changed",
        follow: "knock-on effect",
        load: "load changed",
        price: "provider price changed",
        priced: "priced for the first time",
        same: "unchanged",
      }[f?.kind ?? "same"];
      const d = c ? resourceDelta(c) : null;
      const scaling = f?.scaling ? `, ${f.scaling.text}` : "";
      return `${labels.get(a) ?? a}, ${said}, ${dollars(c?.status === "removed" ? c.before_usd : c?.after_usd)}${d ? `, ${delta(d).text}` : ""}${scaling}`;
    },
    [diagram, faces, labels],
  );
  const focus = useMemo(
    () =>
      diagram.resources
        .map((r) => {
          const c = diagram.changes[r.address];
          const d = c ? resourceDelta(c) : null;
          return { a: r.address, d: Math.abs(d ?? 0) };
        })
        .sort((a, b) => b.d - a.d)[0]?.a ?? null,
    [diagram],
  );
  const drawn = new Set(diagram.resources.map((r) => r.address));
  // Traffic between zones and clouds costs money but has no box of its own.
  const charges = change.resources.filter(
    (r) => !drawn.has(r.address) && (r.before_usd ?? r.after_usd) !== null && visible(r.address),
  );
  return (
    <>
      <ChangeCanvas
        view={diagram}
        faces={faces}
        edgeFaces={edgeFaces}
        visible={visible}
        edgeVisible={edgeVisible}
        describe={describe}
        deployments={byCloud(diagram)}
        focus={focus}
        label="Diagram of the change"
        onOpen={(a) => {
          router.push(`${base}/resource?address=${encodeURIComponent(a)}`);
        }}
      />
      {charges.length ? (
        <p className="flex flex-wrap gap-x-5 gap-y-1 border-t border-line px-[18px] py-2.5 text-caption text-ink-2">
          <span className="text-ink-3">Charges on the lines between them</span>
          {charges.map((r) => (
            <span key={r.address}>
              {r.label} {dollars(view === "before" ? r.before_usd : (r.after_usd ?? r.before_usd))}{" "}
              {view === "both" && resourceDelta(r) ? <Delta value={resourceDelta(r)} /> : null}
            </span>
          ))}
        </p>
      ) : null}
    </>
  );
}
