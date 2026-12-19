/** Shared test fixtures built from the mock dating-app stack. */
import type { Scenario } from "@/lib/api/types";
import { evaluateMock } from "@/lib/mocks/engine";
import { mockGraph } from "@/lib/mocks/graph";
import { mockScenarios } from "@/lib/mocks/scenarios";

export const graph = mockGraph;
export const baseline = mockScenarios[0] as Scenario;
export const evaluation = evaluateMock(baseline, baseline.id, mockGraph);
export function evaluate(patch: Partial<Scenario>) {
  const s = { ...baseline, ...patch };
  return evaluateMock(s, s.id, mockGraph);
}
