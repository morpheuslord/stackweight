"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useDefinitionSet } from "@/lib/api/hooks/definitions";
import { qk } from "@/lib/api/hooks/keys";
import { useProject } from "@/lib/api/hooks/projects";
import { useComparison, useGraph, useScenarios, useUnknowns } from "@/lib/api/hooks/scans";
import type { Scenario } from "@/lib/api/types";
import { parse, readDrivers } from "@/lib/definitions/yamlDoc";
import { duplicateScenario } from "@/lib/scenario/duplicate";
import { useScenarioEditor } from "@/lib/scenario/useScenarioEditor";

/** Everything the scan workspace reads, plus the live scenario editor. */
export function useWorkspace(org: string, slug: string, scanId: string) {
  const client = useQueryClient();
  const project = useProject(org, slug);
  const graph = useGraph(scanId);
  const scenarios = useScenarios(scanId);
  const unknowns = useUnknowns(scanId);
  const definitions = useDefinitionSet(project.data?.id);
  const [scenarioId, setScenarioId] = useState<string | null>(null);
  const [compareWith, setCompareWith] = useState<string | null>(null);

  const list = scenarios.data ?? [];
  const scenario =
    list.find((s) => s.id === scenarioId) ?? list.find((s) => s.is_baseline) ?? list[0];
  const canSave = project.data?.my_permissions.includes("scenario.write") ?? false;
  const editor = useScenarioEditor(scanId, scenario, { canSave });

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

  const saveAs = () => {
    if (!scenario || !editor.input) return;
    const copy = duplicateScenario(
      scenario,
      editor.input,
      `Copy of ${scenario.name}`,
      `scn_local_${String(Date.now())}`,
    );
    client.setQueryData<Scenario[]>(qk.scenarios(scanId), (old) => [...(old ?? []), copy]);
    editor.reset();
    setScenarioId(copy.id);
  };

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
    selectScenario: (id: string) => {
      setScenarioId(id);
      if (compareWith === id) setCompareWith(null);
    },
    compareWith,
    setCompareWith,
    comparison: comparison.data ?? null,
    comparing: compareWith !== null,
  };
}
