"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChartsDock, ChartsToggle } from "@/components/charts/ChartsDock";
import { EChart } from "@/components/charts/EChart";
import { UnknownsDrawer } from "@/components/coverage/UnknownsDrawer";
import { Diagram } from "@/components/diagram/Diagram";
import { CombineSwitch, LensSwitcher } from "@/components/diagram/LensSwitcher";
import { Legend } from "@/components/diagram/Legend";
import { ExplainPanel } from "@/components/ai/ExplainPanel";
import { DriversPanel } from "@/components/drivers/DriversPanel";
import { Inspector } from "@/components/inspector/Inspector";
import { RenameScenarioDialog } from "@/components/scenarios/RenameScenarioDialog";
import { ScanEnvironment } from "@/components/environments/ScanEnvironment";
import { usePlay } from "@/components/scaling/usePlay";
import { ScenarioBar } from "@/components/scenarios/ScenarioBar";
import { CalcProgressView } from "@/components/ui/CalcProgress";
import { BandSwatch } from "@/components/ui/BandSwatch";
import { Button } from "@/components/ui/Button";
import { QueryState } from "@/components/ui/QueryState";
import { cn } from "@/lib/cn";
import { toSankey, type ChartPalette } from "@/lib/charts/adapters";
import { useMapOfScan } from "@/lib/api/hooks/security";
import { useMe } from "@/lib/api/hooks/auth";
import { useRegisterCommands, type Command } from "@/lib/commands";
import { inCode, unreadParts, withoutPrice } from "@/lib/coverage";
import { serviceTag } from "@/lib/diagram/tag";
import { withTraffic } from "@/lib/diagram/traffic";
import { count, percent } from "@/lib/format";
import { bandOf, resourceBands } from "@/lib/lenses/bands";
import { LENS_LABEL, LENS_ORDER, lensesFor, type LensId } from "@/lib/lenses/types";
import { plural } from "@/lib/summary/text";
import { percentDone, type CalcProgress } from "@/lib/progress";
import { review } from "@/lib/review";
import { EvaluationFailed } from "./EvaluationFailed";
import { NothingRead } from "./NothingRead";
import { useWorkspace } from "./useWorkspace";

/** The foot of the workspace: what the scan holds and whether the figures are current. */
function StatusBar({
  resources,
  workedOut,
  free,
  unpriced,
  assumed,
  definitions,
  pending,
  progress,
  charts,
}: {
  /** What stands in the files, as the page's head counts it. */
  resources: number;
  /** What the map has beside them, such as the standby copy of a database. */
  workedOut: number;
  free: number;
  unpriced: number;
  assumed: number;
  definitions: string | null;
  pending: boolean;
  /** The running evaluation's progress, for the percentage beside "evaluating". */
  progress?: CalcProgress | null;
  /** The charts toggle, at the right end. */
  charts?: ReactNode;
}) {
  return (
    <footer className="flex h-[30px] shrink-0 items-center gap-4 overflow-hidden max-sm:h-auto max-sm:min-h-[30px] max-sm:flex-wrap max-sm:gap-x-2 max-sm:gap-y-0 border-t border-line bg-surface px-4 text-caption whitespace-nowrap text-ink-3 max-sm:gap-2">
      <span>
        {plural(resources, "resource")}
        {workedOut ? (
          <span
            className="max-sm:hidden"
            title="Not in your files, but on the map: parts that follow from them, such as the standby copy of a database, and services outside the stack."
          >
            , {count(workedOut)} more worked out
          </span>
        ) : null}
      </span>
      <span aria-hidden className="max-sm:hidden">
        ·
      </span>
      <span className="max-sm:hidden">{count(free)} free</span>
      <span aria-hidden>·</span>
      <span className={unpriced ? "text-warn" : undefined}>{count(unpriced)} unpriced</span>
      <span aria-hidden className="max-sm:hidden">
        ·
      </span>
      <span className="max-sm:hidden">{count(assumed)} assumed</span>
      <span className="flex-1" />
      {definitions ? (
        <span className="font-mono text-[11px] max-sm:hidden">{definitions}</span>
      ) : null}
      <span className="flex items-center gap-1.5">
        <span
          aria-hidden
          className={cn("size-[7px] rounded-full", pending ? "bg-line-strong" : "bg-band-low")}
        />
        {pending ? evaluatingLabel(progress) : "up to date"}
      </span>
      {charts}
    </footer>
  );
}

/** "evaluating", with the percentage once the server reports one. */
function evaluatingLabel(progress: CalcProgress | null | undefined): string {
  const pct = percentDone(progress);
  return pct === null ? "evaluating" : `evaluating, ${String(pct)}%`;
}

/** The scan workspace: scenario bar, drivers, diagram, inspector, charts and the coverage drawer. */
export function Workspace({
  org,
  slug,
  scanId,
  lens,
  node,
}: {
  org: string;
  slug: string;
  scanId: string;
  /** Where a link leads to: a lens and a resource. */
  lens?: string | undefined;
  node?: string | undefined;
}) {
  const [dockOpen, setDockOpen] = useState(false);
  // The sweep is the slow part of an evaluation, so it is only asked for while the charts show.
  const w = useWorkspace(org, slug, scanId, { sweep: dockOpen });
  const me = useMe();
  const [lenses, setLenses] = useState<LensId[]>([
    [...LENS_ORDER, "security" as const].find((id) => id === lens) ?? "load",
  ]);
  const [combine, setCombine] = useState(false);
  const [selected, setSelected] = useState<string | null>(node ?? "aws_db_instance.main");
  const [renaming, setRenaming] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const inspectorHeading = useRef<HTMLHeadingElement>(null);
  const { editor } = w;
  const evaluation = editor.evaluation;
  const load = evaluation?.load;
  const drawn = w.graph.data;
  const security = useMapOfScan(w.project.data, scanId);
  // In two steps: an edit that changes no path gives the same object back, and the diagram keeps
  // its layout and the viewport for as long as it does.
  const flowing = useMemo(() => (drawn && load ? withTraffic(drawn, load) : drawn), [drawn, load]);
  const view = useMemo(
    () => (flowing && security ? { ...flowing, security } : flowing),
    [flowing, security],
  );
  const offered = useMemo(() => lensesFor(view), [view]);

  const play = usePlay(evaluation?.timeline);

  const loadRes = load?.resources;
  const bands = useMemo(() => (load ? resourceBands(load) : {}), [load]);
  const division = evaluation?.load.division;
  const sankey = useCallback(
    (p: ChartPalette) =>
      division && view
        ? toSankey(division, p, view, bands)
        : { option: {}, table: { caption: "", headers: [], rows: [] } },
    [division, view, bands],
  );
  const own = useMemo(() => (view?.resources ?? []).filter(inCode), [view]);
  const unread = view && evaluation ? unreadParts(view, evaluation.estimate.coverage) : null;
  const divisionOnly = lenses.length === 1 && lenses[0] === "division";

  // Keys from 1 on pick a lens and / jumps to the resource search, unless typing in a field.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (t?.closest("input, textarea, select, [contenteditable=true], [role=dialog]")) return;
      const n = Number(e.key);
      if (n >= 1 && n <= offered.length) {
        const id = offered[n - 1];
        if (id) setLenses([id]);
      } else if (e.key === "/") {
        const input = document.querySelector<HTMLInputElement>("[data-diagram-search]");
        if (input) {
          e.preventDefault();
          input.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [offered]);

  const resources = view?.resources;
  const commands = useMemo<Command[]>(() => {
    const list: Command[] = offered.map((id, i) => ({
      id: `lens-${id}`,
      group: "actions",
      label: `Switch to the ${LENS_LABEL[id]} view`,
      keys: [String(i + 1)],
      run: () => {
        setLenses([id]);
      },
    }));
    for (const r of resources ?? []) {
      const u = loadRes?.[r.address]?.peak_utilisation;
      const b = u === null || u === undefined ? null : bandOf(u);
      list.push({
        id: `res-${r.address}`,
        group: "resources in this scan",
        label: r.label,
        tag: serviceTag(r.type),
        detail: r.address,
        aside:
          b && u !== null && u !== undefined ? (
            <span className={`fig flex items-center gap-1.5 font-semibold t-${b}`}>
              <BandSwatch band={b} />
              {percent(u)}
            </span>
          ) : null,
        run: () => {
          setSelected(r.address);
        },
      });
    }
    return list;
  }, [resources, loadRes, offered]);
  useRegisterCommands("workspace", commands);

  const toReview = useMemo(
    () => review(w.unknowns.data?.items ?? [], evaluation?.estimate).count,
    [w.unknowns.data, evaluation?.estimate],
  );
  const deltas = useMemo(() => {
    if (!w.comparing || !w.comparison) return null;
    return Object.fromEntries(
      w.comparison.resources.map((d) => [
        d.address,
        { cost: d.cost_delta, utilisation: d.utilisation_delta },
      ]),
    );
  }, [w.comparing, w.comparison]);

  return (
    <main
      id="main"
      className="flex min-h-[calc(100dvh-53px)] flex-col lg:h-[calc(100dvh-53px)] lg:min-h-[640px]"
    >
      <h1 className="sr-only">Scan workspace</h1>
      <ScenarioBar
        scenarios={w.scenarios}
        scenarioId={w.scenario?.id ?? ""}
        onScenario={w.selectScenario}
        compareWith={w.compareWith}
        onCompare={w.setCompareWith}
        evaluation={evaluation}
        view={view}
        pending={editor.pending}
        progress={editor.progress}
        dirty={editor.dirty}
        canSave={w.canSave}
        unknownCount={toReview}
        onOpenCoverage={() => {
          setDrawerOpen(true);
        }}
        onSaveAs={w.saveAs}
        onReset={editor.reset}
        isBaseline={w.scenario?.is_baseline ?? true}
        busy={w.busy}
        exporting={w.exporting}
        onSave={w.saveChanges}
        onDelete={() => {
          if (
            window.confirm(
              `Delete the scenario "${w.scenario?.name ?? ""}"? This cannot be undone.`,
            )
          ) {
            w.deleteScenario();
          }
        }}
        onRename={() => {
          setRenaming(true);
        }}
        onExport={w.exportScenario}
        lenses={
          <LensSwitcher active={lenses} offered={offered} combine={combine} onChange={setLenses} />
        }
      />
      {renaming && w.scenario ? (
        <RenameScenarioDialog
          name={w.scenario.name}
          busy={w.busy}
          error={w.saveError}
          onRename={(name) => {
            w.renameScenario(name, () => {
              setRenaming(false);
            });
          }}
          onClose={() => {
            setRenaming(false);
          }}
        />
      ) : null}
      {w.conflict ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 border-b border-line bg-error-weak px-4 py-2 text-caption text-ink"
        >
          <span>
            Someone else saved &ldquo;{w.conflict.name}&rdquo; after you opened it (now version{" "}
            {w.conflict.version}). Keep their version and drop your changes, or save yours over it.
          </span>
          <span className="ml-auto flex gap-2">
            <Button size="sm" variant="secondary" onClick={w.keepTheirs}>
              Keep their version
            </Button>
            <Button size="sm" variant="danger" onClick={w.overwrite} pending={w.busy}>
              Save mine over it
            </Button>
          </span>
        </div>
      ) : null}
      {w.error ? (
        <p
          role="alert"
          className="border-b border-line bg-error-weak px-4 py-1.5 text-caption text-ink"
        >
          {w.error}
        </p>
      ) : null}
      {editor.error && evaluation ? (
        <EvaluationFailed message={editor.error} onRetry={editor.retry} banner />
      ) : null}
      {!w.canSave && w.project.data ? (
        <p
          role="status"
          className="border-b border-line bg-warn-weak px-4 py-1.5 text-caption text-ink"
        >
          Changes are not saved. You have view access.
        </p>
      ) : null}
      <QueryState query={w.graph} what="the diagram">
        {view && evaluation && editor.input ? (
          <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[288px_minmax(0,1fr)_350px] lg:overflow-hidden">
            <aside
              aria-label="Load drivers"
              className="min-h-0 overflow-y-auto border-r border-line bg-surface"
            >
              <DriversPanel
                environment={
                  <ScanEnvironment
                    base={`/${org}/p/${slug}`}
                    project={w.project.data}
                    scanId={scanId}
                    scaling={evaluation.scaling}
                  />
                }
                drivers={w.drivers}
                inputs={editor.input.load_inputs}
                load={evaluation.load}
                definitionsHref={`/${org}/p/${slug}/definitions`}
                definitionLabel={
                  w.definitions.data
                    ? `${w.definitions.data.name} v${String(w.definitions.data.versions[0]?.version ?? 1)}`
                    : "loading"
                }
                onDriver={editor.setDriver}
                onLoad={editor.setLoad}
                onReset={editor.reset}
                dirty={editor.dirty}
                scenarioName={w.scenario?.name ?? "this scenario"}
              />
            </aside>
            <section
              aria-label="Diagram"
              className="relative flex min-h-[420px] flex-col max-lg:order-first max-lg:h-[76dvh] max-lg:border-b max-lg:border-line max-lg:has-[[data-view=overtime]]:h-auto"
            >
              {unread ? (
                <NothingRead
                  parts={unread}
                  coverageHref={
                    w.project.data?.latest_scan?.id === scanId ? `/${org}/p/${slug}/coverage` : null
                  }
                  onOpenCoverage={() => {
                    setDrawerOpen(true);
                  }}
                />
              ) : null}
              {divisionOnly && !unread ? (
                <div className="canvas-grid relative flex min-h-0 flex-1 flex-col px-5 pt-4 pb-3">
                  <div
                    aria-hidden
                    className="relative h-5 font-mono text-[11px] whitespace-nowrap text-ink-3"
                  >
                    <span className="absolute left-[1.5%]">drivers</span>
                    <span className="absolute left-[43%] max-sm:hidden">actions</span>
                    <span className="absolute right-0">resources, load at peak</span>
                  </div>
                  <div className="min-h-0 flex-1">
                    <EChart title="Which driver loads which resource" build={sankey} height={600} />
                  </div>
                  <div className="legend mt-2 self-start rounded-control border border-line bg-surface px-3 py-1.5 text-[11.5px] shadow-[var(--shadow-1)]">
                    <span>
                      <span className="swatch bg-ink-3 opacity-40" /> operations per second
                    </span>
                    <span>
                      <span className="swatch fill-low" />
                      <span className="swatch fill-mid" />
                      <span className="swatch fill-high" /> a flow takes the band of its resource,
                      grey without a capacity figure
                    </span>
                  </div>
                </div>
              ) : null}
              {unread ? null : (
                <div className={divisionOnly ? "hidden" : "min-h-0 flex-1"}>
                  <Diagram
                    view={view}
                    evaluation={evaluation}
                    lenses={lenses}
                    selected={selected}
                    onSelect={setSelected}
                    onOpen={() => inspectorHeading.current?.focus()}
                    deltas={deltas}
                    userId={me.data?.id ?? null}
                    profile={editor.input.load_inputs.load_profile ?? null}
                    onProfile={(p) => {
                      editor.setLoad({ load_profile: p });
                    }}
                    play={play}
                    toolbar={
                      <div className="flex h-8 items-center rounded-control border border-line-2 bg-surface px-2.5 text-[12px] shadow-[var(--shadow-1)]">
                        <CombineSwitch
                          active={lenses}
                          combine={combine}
                          onChange={setLenses}
                          onCombineChange={setCombine}
                        />
                      </div>
                    }
                    footer={
                      <Legend
                        active={lenses}
                        actions={evaluation.load.division.actions}
                        total={evaluation.estimate.total_monthly}
                        peakFactor={evaluation.load.peak_factor}
                        scaling={
                          evaluation.scaling?.length && lenses[0] !== "security"
                            ? { now: play?.at != null }
                            : null
                        }
                      />
                    }
                  />
                </div>
              )}
              {editor.pending ? (
                <span className="absolute top-14 left-1/2 z-20 -translate-x-1/2">
                  <span role="status" className="sr-only">
                    Updating the estimate
                  </span>
                  <CalcProgressView
                    variant="pill"
                    label="Evaluation progress"
                    idle="Updating the estimate"
                    progress={editor.progress}
                    className="max-w-[min(560px,70vw)]"
                  />
                </span>
              ) : null}
            </section>
            <aside
              aria-label="Inspector"
              className="min-h-0 overflow-y-auto border-l border-line bg-surface"
            >
              <Inspector
                ref={inspectorHeading}
                view={view}
                evaluation={evaluation}
                address={selected}
                overrides={editor.input.overrides}
                canEdit
                onOverride={editor.applyOverride}
                onToggle={editor.toggle}
                scanId={scanId}
                input={editor.input}
                play={play}
                settled={!editor.pending}
                lenses={lenses}
                project={w.project.data}
                onSelect={setSelected}
                onClose={() => {
                  setSelected(null);
                }}
              />
              {lenses[0] === "security" ? null : (
                <ExplainPanel
                  scanId={scanId}
                  input={editor.input}
                  lens={lenses[0] ?? "load"}
                  address={view.resources.some((r) => r.address === selected) ? selected : null}
                  org={org}
                />
              )}
            </aside>
          </div>
        ) : editor.error ? (
          <div className="max-w-md p-8">
            <EvaluationFailed message={editor.error} onRetry={editor.retry} />
          </div>
        ) : (
          <div className="max-w-md p-8">
            <span role="status" className="sr-only">
              Evaluating the scenario
            </span>
            <CalcProgressView
              variant="block"
              label="Evaluation progress"
              idle="Evaluating the scenario"
              progress={editor.progress}
            />
          </div>
        )}
      </QueryState>
      {view && evaluation && dockOpen ? (
        <div className="relative z-20 max-h-[42vh] shrink-0 overflow-y-auto">
          <ChartsDock
            evaluation={evaluation}
            view={view}
            comparison={w.comparison}
            sweepProgress={editor.sweepProgress}
            onClose={() => {
              setDockOpen(false);
            }}
          />
        </div>
      ) : null}
      {view && evaluation ? (
        <StatusBar
          resources={own.length}
          workedOut={view.resources.length - own.length}
          free={own.filter((r) => evaluation.estimate.resources[r.address]?.monthly === 0).length}
          unpriced={withoutPrice(evaluation.estimate.coverage)}
          assumed={evaluation.estimate.coverage.priced_with_assumptions}
          definitions={
            w.definitions.data
              ? `definitions v${String(w.definitions.data.versions[0]?.version ?? 1)}`
              : null
          }
          pending={editor.pending}
          progress={editor.progress}
          charts={
            <ChartsToggle
              open={dockOpen}
              onToggle={() => {
                setDockOpen((o) => !o);
              }}
            />
          }
        />
      ) : null}
      {evaluation && w.unknowns.data && w.scenario ? (
        <UnknownsDrawer
          open={drawerOpen}
          onClose={() => {
            setDrawerOpen(false);
          }}
          items={w.unknowns.data.items}
          evaluation={evaluation}
          scenarioName={w.scenario.name}
          onApply={(fills) => {
            editor.fill(fills);
          }}
        />
      ) : null}
    </main>
  );
}
