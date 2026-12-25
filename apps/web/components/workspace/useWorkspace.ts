"use client";

import { useMemo, useState } from "react";
import { useDefinitionSet } from "@/lib/api/hooks/definitions";
import { useProject } from "@/lib/api/hooks/projects";
import {
  useAdoptScenario,
  useComparison,
  useCreateScenario,
  useDeleteScenario,
  useExportScenario,
  useGraph,
  useSaveScenario,
  useScenarios,
  useUnknowns,
} from "@/lib/api/hooks/scans";
import { errorMessage, ScenarioConflictError } from "@/lib/api/errors";
import type { Scenario } from "@/lib/api/types";
import { parse, readDrivers } from "@/lib/definitions/yamlDoc";
import { inputOf, useScenarioEditor } from "@/lib/scenario/useScenarioEditor";

/** Everything the scan workspace reads, plus the live scenario editor and its saves. */
export function useWorkspace(
  org: string,
  slug: string,
  scanId: string,
  opts: { sweep?: boolean } = {},
) {
  const project = useProject(org, slug);
  const graph = useGraph(scanId);
  const scenarios = useScenarios(scanId);
  const unknowns = useUnknowns(scanId);
  const definitions = useDefinitionSet(project.data?.id);
  const create = useCreateScenario(scanId);
  const save = useSaveScenario(scanId);
  const remove = useDeleteScenario(scanId);
  const adopt = useAdoptScenario(scanId);
  const exporter = useExportScenario();
  const [scenarioId, setScenarioId] = useState<string | null>(null);
  const [compareWith, setCompareWith] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Scenario | null>(null);

  const list = scenarios.data ?? [];
  const scenario =
    list.find((s) => s.id === scenarioId) ?? list.find((s) => s.is_baseline) ?? list[0];
  const canSave = project.data?.my_permissions.includes("scenario.write") ?? false;
  const editor = useScenarioEditor(scanId, scenario, { canSave, sweep: opts.sweep ?? false });

  const current: Scenario | undefined =
    scenario && editor.input ? { ...scenario, ...editor.input } : undefined;
  const baseline = list.find((s) => s.is_baseline);
  // Compare against the chosen scenario, or against the baseline once the open one differs from it.
  const against = compareWith ? list.find((s) => s.id === compareWith) : baseline;
  const differs =
    Boolean(compareWith) || editor.dirty || (against !== undefined && against.id !== current?.id);
  const comparison = useComparison(scanId, against, differs ? current : undefined);

  const drivers = useMemo(
    () => (definitions.data ? readDrivers(parse(definitions.data.source_yaml)) : []),
    [definitions.data],
  );

  const select = (id: string) => {
    setScenarioId(id);
    setConflict(null);
    if (compareWith === id) setCompareWith(null);
  };

  /** Saves the edits as a new scenario (the baseline itself never changes). */
  const saveAs = () => {
    if (!scenario || !editor.input) return;
    const name = `Copy of ${scenario.name}`;
    create.mutate(
      { name, input: { ...editor.input, name } },
      {
        onSuccess: (created) => {
          editor.reset();
          select(created.id);
        },
      },
    );
  };

  /** Saves the edits to the open scenario with If-Match; a 409 opens the conflict choice. */
  const saveChanges = (over?: Scenario) => {
    if (!scenario || scenario.is_baseline || !editor.input) return;
    const target = over ? { ...scenario, version: over.version } : scenario;
    save.mutate(
      { scenario: target, input: editor.input },
      {
        onSuccess: () => {
          setConflict(null);
          editor.reset();
        },
        onError: (error) => {
          if (error instanceof ScenarioConflictError) setConflict(error.current);
        },
      },
    );
  };

  /** Gives the open scenario another name; edits that aren't saved yet stay as they are. */
  const renameScenario = (name: string, done: () => void) => {
    if (!scenario || scenario.is_baseline) return;
    save.mutate(
      { scenario, input: { ...inputOf(scenario), name } },
      {
        onSuccess: () => {
          setConflict(null);
          editor.renamed(name);
          done();
        },
        onError: (error) => {
          if (!(error instanceof ScenarioConflictError)) return;
          setConflict(error.current);
          done();
        },
      },
    );
  };

  const deleteScenario = () => {
    if (!scenario || scenario.is_baseline) return;
    const id = scenario.id;
    remove.mutate(id, {
      onSuccess: () => {
        editor.reset();
        setScenarioId(null);
        if (compareWith === id) setCompareWith(null);
      },
    });
  };

  const mutationError = [create.error, save.error, remove.error, exporter.error].find(
    (e) => e && !(e instanceof ScenarioConflictError),
  );

  return {
    project,
    graph,
    scenarios: list,
    unknowns,
    definitions,
    drivers,
    scenario,
    editor,
    canSave,
    saveAs,
    saveChanges: () => {
      saveChanges();
    },
    deleteScenario,
    renameScenario,
    exportScenario: (format: "csv" | "json") => {
      if (scenario) exporter.mutate({ scenario, format });
    },
    busy: create.isPending || save.isPending || remove.isPending,
    exporting: exporter.isPending,
    /** Why the last save was refused, but for a conflict, which asks for a choice. */
    saveError: save.error instanceof ScenarioConflictError ? null : save.error,
    error: mutationError ? errorMessage(mutationError) : null,
    /** The server's copy after a refused save, until the person chooses. */
    conflict,
    keepTheirs: () => {
      if (!conflict) return;
      adopt(conflict);
      setConflict(null);
      editor.reset();
    },
    overwrite: () => {
      if (conflict) saveChanges(conflict);
    },
    selectScenario: select,
    compareWith,
    setCompareWith,
    comparison: comparison.data ?? null,
    comparing: compareWith !== null,
  };
}
