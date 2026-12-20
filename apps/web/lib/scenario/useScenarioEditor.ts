"use client";

import { useMemo, useState } from "react";
import { useEvaluation } from "../api/hooks/scans";
import type { JSONValue, LoadInputs, Scenario, ScenarioInput } from "../api/types";
import { useDebouncedValue } from "./debounce";

export const EDIT_DEBOUNCE_MS = 250;

function inputOf(s: Scenario): ScenarioInput {
  return {
    name: s.name,
    overrides: s.overrides,
    toggles: s.toggles,
    added_resources: s.added_resources,
    unknown_fills: s.unknown_fills,
    load_inputs: s.load_inputs,
    pricing_adjustments: s.pricing_adjustments,
  };
}

export interface ScenarioEditor {
  input: ScenarioInput | undefined;
  evaluation: ReturnType<typeof useEvaluation>["data"];
  /** True while an edit waits for its debounce or its evaluation: show the old result dimmed. */
  pending: boolean;
  dirty: boolean;
  applyOverride: (address: string, attribute: string, value: JSONValue) => void;
  toggle: (address: string, on: boolean) => void;
  setDriver: (name: string, value: number) => void;
  setLoad: (patch: Partial<Omit<LoadInputs, "drivers">>) => void;
  fill: (fills: {
    attributes?: Record<string, Record<string, JSONValue>>;
    variables?: Record<string, JSONValue>;
  }) => void;
  reset: () => void;
}

/**
 * Live scenario editing. Edits change a local draft; after 250 ms without another edit the
 * draft is evaluated. The previous evaluation stays visible (dimmed by the caller) until the
 * new one arrives.
 *
 * Every edit evaluates inline (POST /scans/{id}/evaluate) without saving. Saving is an
 * explicit step in the workspace: PATCH with If-Match, where a 409 offers the server's copy.
 */
export function useScenarioEditor(
  scanId: string,
  scenario: Scenario | undefined,
  _opts: { canSave: boolean },
): ScenarioEditor {
  const [draft, setDraft] = useState<{ id: string; input: ScenarioInput } | null>(null);
  const base = useMemo(() => (scenario ? inputOf(scenario) : undefined), [scenario]);
  const input = draft && draft.id === scenario?.id ? draft.input : base;
  const debounced = useDebouncedValue(input, EDIT_DEBOUNCE_MS);
  const query = useEvaluation(scanId, scenario?.id, debounced);

  const update = (fn: (i: ScenarioInput) => ScenarioInput) => {
    if (!scenario || !input) return;
    setDraft({ id: scenario.id, input: fn(input) });
  };

  return {
    input,
    evaluation: query.data,
    pending: query.isPlaceholderData || query.isFetching || input !== debounced,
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
      }));
    },
    reset: () => {
      setDraft(null);
    },
  };
}
