"use client";

import { useMemo, useRef, useState } from "react";
import { ChartsDock } from "@/components/charts/ChartsDock";
import { UnknownsDrawer } from "@/components/coverage/UnknownsDrawer";
import { Diagram } from "@/components/diagram/Diagram";
import { LensSwitcher } from "@/components/diagram/LensSwitcher";
import { Legend } from "@/components/diagram/Legend";
import { DriversPanel } from "@/components/drivers/DriversPanel";
import { Inspector } from "@/components/inspector/Inspector";
import { ScenarioBar } from "@/components/scenarios/ScenarioBar";
import { Button } from "@/components/ui/Button";
import { QueryState } from "@/components/ui/QueryState";
import { cn } from "@/lib/cn";
import type { LensId } from "@/lib/lenses/types";
import { useWorkspace } from "./useWorkspace";

/** The scan workspace: scenario bar, drivers, diagram, inspector, charts and the coverage drawer. */
export function Workspace({ org, slug, scanId }: { org: string; slug: string; scanId: string }) {
  const w = useWorkspace(org, slug, scanId);
  const [lenses, setLenses] = useState<LensId[]>(["load"]);
  const [combine, setCombine] = useState(false);
  const [selected, setSelected] = useState<string | null>("aws_db_instance.main");
  const [dockOpen, setDockOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const inspectorHeading = useRef<HTMLHeadingElement>(null);
  const { editor } = w;
  const evaluation = editor.evaluation;
  const view = w.graph.data;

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
    <main id="main" className="flex h-[calc(100dvh-52px)] min-h-[640px] flex-col">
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
        dirty={editor.dirty}
        canSave={w.canSave}
        unknownCount={w.unknowns.data?.items.length ?? 0}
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
        onExport={w.exportScenario}
      />
      {w.conflict ? (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 border-b border-band-high bg-band-high-weak px-4 py-2 text-caption text-ink"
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
          className="border-b border-band-high bg-band-high-weak px-4 py-1.5 text-caption text-ink"
        >
          {w.error}
        </p>
      ) : null}
      {!w.canSave && w.project.data ? (
        <p
          role="status"
          className="border-b border-band-mid bg-band-mid-weak px-4 py-1.5 text-caption text-ink"
        >
          Changes are not saved. You have view access.
        </p>
      ) : null}
      <QueryState query={w.graph} what="the diagram">
        {view && evaluation && editor.input ? (
          <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[264px_minmax(0,1fr)_356px]">
            <aside
              aria-label="Load drivers"
              className="min-h-0 overflow-y-auto border-r border-line bg-surface"
            >
              <DriversPanel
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
              />
            </aside>
            <section
              aria-label="Diagram"
              className={cn(
                "flex min-h-[420px] flex-col transition-opacity",
                editor.pending && "opacity-70",
              )}
            >
              <div className="min-h-0 flex-1">
                <Diagram
                  view={view}
                  evaluation={evaluation}
                  lenses={lenses}
                  selected={selected}
                  onSelect={setSelected}
                  onOpen={() => inspectorHeading.current?.focus()}
                  deltas={deltas}
                  toolbar={
                    <LensSwitcher
                      active={lenses}
                      combine={combine}
                      onChange={setLenses}
                      onCombineChange={setCombine}
                    />
                  }
                />
              </div>
              <div className="border-t border-line bg-surface px-3 py-2">
                <Legend active={lenses} actions={evaluation.load.division.actions} />
              </div>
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
              />
            </aside>
          </div>
        ) : (
          <p role="status" className="p-8 text-ink-3">
            Evaluating the scenario
          </p>
        )}
      </QueryState>
      {view && evaluation ? (
        <div className={cn("shrink-0 overflow-y-auto", dockOpen && "max-h-[42vh]")}>
          <ChartsDock
            evaluation={evaluation}
            view={view}
            comparison={w.comparison}
            open={dockOpen}
            onToggle={() => {
              setDockOpen((o) => !o);
            }}
          />
        </div>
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
