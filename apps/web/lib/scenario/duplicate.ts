import type { Scenario, ScenarioInput } from "../api/types";

/** A new, unsaved-on-server copy of a scenario with the current edits; never the baseline. */
export function duplicateScenario(
  source: Scenario,
  input: ScenarioInput,
  name: string,
  id: string,
): Scenario {
  return {
    ...structuredClone(input),
    id,
    scan_id: source.scan_id,
    name,
    is_baseline: false,
    version: "0",
  };
}
