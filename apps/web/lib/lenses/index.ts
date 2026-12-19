import type { Evaluation, GraphView } from "../api/types";
import { bottlenecksLens } from "./bottlenecks";
import { combine } from "./combine";
import { costLens } from "./cost";
import { divisionLens } from "./division";
import { loadLens } from "./load";
import type { Lens, LensId, LensStyles } from "./types";

export const LENSES: Record<LensId, Lens> = {
  load: loadLens,
  cost: costLens,
  bottlenecks: bottlenecksLens,
  division: divisionLens,
};

/** Runs the active lenses and merges them. */
export function styleFor(active: LensId[], evaluation: Evaluation, view: GraphView): LensStyles {
  const styles: Partial<Record<LensId, LensStyles>> = {};
  for (const id of active) styles[id] = LENSES[id](evaluation, view);
  return combine(active, styles);
}
