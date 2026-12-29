"use client";

import { useMemo, useState } from "react";
import { errorMessage } from "../api/errors";
import { useEvaluation, useSweepEvaluation } from "../api/hooks/scans";
import type {
  Evaluation,
  JSONValue,
  LoadInputs,
  Scenario,
  ScenarioInput,
  Sweep,
} from "../api/types";
import type { CalcProgress } from "../progress";
import { mergeUsage } from "../review";
import { useDebouncedValue } from "./debounce";

export const EDIT_DEBOUNCE_MS = 250;

export function inputOf(s: Scenario): ScenarioInput {
  return {
    name: s.name,
    overrides: s.overrides,
    toggles: s.toggles,
    added_resources: s.added_resources,
    unknown_fills: s.unknown_fills,
    usage: s.usage ?? {},
    load_inputs: s.load_inputs,
    pricing_adjustments: s.pricing_adjustments,
  };
}

export interface ScenarioEditor {
  input: ScenarioInput | undefined;
  evaluation: ReturnType<typeof useEvaluation>["data"];
  /** True while an edit waits for its debounce or its evaluation: show the old result dimmed. */
  pending: boolean;
  /** The running evaluation's latest progress report, while it runs. */
  progress: CalcProgress | null;
  /** The running sweep's latest progress report, while the sweep is computed. */
  sweepProgress: CalcProgress | null;
  /** Why the last evaluation failed, once it has stopped; null while it runs or after success. */
  error: string | null;
  /** Ask for the failed evaluation again. */
  retry: () => void;
  dirty: boolean;
  applyOverride: (address: string, attribute: string, value: JSONValue) => void;
  toggle: (address: string, on: boolean) => void;
  setDriver: (name: string, value: number) => void;
  setLoad: (patch: Partial<Omit<LoadInputs, "drivers">>) => void;
  fill: (fills: {
    attributes?: Record<string, Record<string, JSONValue>>;
    variables?: Record<string, JSONValue>;
    usage?: Record<string, Record<string, number>>;
  }) => void;
  reset: () => void;
  /** Keeps the edits made so far when the scenario gets another name. */
  renamed: (name: string) => void;
}

/** The evaluation with the separately computed sweep filled in, or marked pending. */
export function withSweep(
  evaluation: Evaluation | undefined,
  sweep: { data: Evaluation | undefined; isError: boolean; partial?: Sweep | null } | null,
): Evaluation | undefined {
  if (!evaluation || !sweep) return evaluation;
  if (sweep.data) {
    return {
      ...evaluation,
      sweep_status: sweep.data.load.sweep ? "done" : sweep.data.sweep_status,
      load: { ...evaluation.load, sweep: sweep.data.load.sweep },
    };
  }
  if (sweep.isError) return { ...evaluation, sweep_status: "unavailable" };
  if (sweep.partial) {
    return {
      ...evaluation,
      sweep_status: "partial",
      load: { ...evaluation.load, sweep: sweep.partial },
    };
  }
  return { ...evaluation, sweep_status: "pending" };
}

/**
 * Live scenario editing. Edits change a local draft; after 250 ms without another edit the
 * draft is evaluated. The previous evaluation stays visible (dimmed by the caller) until the
 * new one arrives.
 *
 * Every edit evaluates inline (POST /scans/{id}/evaluate) without saving. Saving is an
 * explicit step in the workspace: PATCH with If-Match, where a 409 offers the server's copy.
 * An edit's evaluation has no load sweep; with `sweep` set (the charts are open) the sweep
 * is asked for once the evaluation settles, and its progress is reported.
 */
export function useScenarioEditor(
  scanId: string,
  scenario: Scenario | undefined,
  opts: { canSave: boolean; sweep?: boolean },
): ScenarioEditor {
  const [draft, setDraft] = useState<{ id: string; input: ScenarioInput } | null>(null);
  const base = useMemo(() => (scenario ? inputOf(scenario) : undefined), [scenario]);
  const input = draft && draft.id === scenario?.id ? draft.input : base;
  const debounced = useDebouncedValue(input, EDIT_DEBOUNCE_MS);
  const query = useEvaluation(scanId, scenario?.id, debounced);
  // The last one that worked stays when an edit cannot be evaluated: without it the sliders
  // would go too, and with them the way to put the value right.
  const [worked, setWorked] = useState<{ scanId: string; data: Evaluation }>();
  if (query.data && (worked?.data !== query.data || worked.scanId !== scanId)) {
    setWorked({ scanId, data: query.data });
  }
  const kept = query.isError && worked?.scanId === scanId ? worked.data : undefined;
  const data = query.data ?? kept;
  const needSweep = Boolean(
    opts.sweep &&
    query.data &&
    !query.isPlaceholderData &&
    query.data.sweep_status === "not_requested",
  );
  const sweep = useSweepEvaluation(scanId, scenario?.id, debounced, needSweep);
  const sweepData = sweep.data;
  const sweepFailed = sweep.isError;
  const sweepPartial = sweep.partial;
  const evaluation = useMemo(
    () =>
      withSweep(
        data,
        needSweep ? { data: sweepData, isError: sweepFailed, partial: sweepPartial } : null,
      ),
    [data, needSweep, sweepData, sweepFailed, sweepPartial],
  );

  const update = (fn: (i: ScenarioInput) => ScenarioInput) => {
    if (!scenario || !input) return;
    setDraft({ id: scenario.id, input: fn(input) });
  };

  return {
    input,
    evaluation,
    pending: query.isPlaceholderData || query.isFetching || input !== debounced,
    progress: query.progress,
    sweepProgress: needSweep ? sweep.progress : null,
    error: query.isError && !query.isFetching ? errorMessage(query.error) : null,
    retry: () => {
      void query.refetch();
    },
    dirty: Boolean(draft && draft.id === scenario?.id),
    applyOverride: (address, attribute, value) => {
      update((i) => ({
        ...i,
        overrides: { ...i.overrides, [address]: { ...i.overrides[address], [attribute]: value } },
      }));
    },
    toggle: (address, on) => {
      update((i) => ({ ...i, toggles: { ...i.toggles, [address]: on } }));
    },
    setDriver: (name, value) => {
      update((i) => ({
        ...i,
        load_inputs: { ...i.load_inputs, drivers: { ...i.load_inputs.drivers, [name]: value } },
      }));
    },
    setLoad: (patch) => {
      update((i) => ({ ...i, load_inputs: { ...i.load_inputs, ...patch } }));
    },
    fill: (fills) => {
      update((i) => ({
        ...i,
        unknown_fills: {
          attributes: { ...i.unknown_fills.attributes, ...fills.attributes },
          variables: { ...i.unknown_fills.variables, ...fills.variables },
        },
        usage: mergeUsage(i.usage, fills.usage),
      }));
    },
    reset: () => {
      setDraft(null);
    },
    renamed: (name) => {
      setDraft((d) => (d ? { ...d, input: { ...d.input, name } } : d));
    },
  };
}
