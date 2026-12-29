import type { ClassSuggestion, Evaluation, GraphView } from "../api/types";
import type { LensId } from "../lenses/types";
import { accessSummary } from "./access";
import { bottleneckSummary } from "./bottlenecks";
import { costSummary } from "./cost";
import { divisionSummary } from "./division";
import { loadSummary } from "./load";
import { securitySummary } from "./security";
import type { Summary } from "./text";

export { refTo } from "./names";
export { resourceSummary } from "./resource";
export { plain, type Part, type Point, type Ref, type Sentence, type Summary } from "./text";

/** The whole-stack summary for one view of the diagram. */
export function summaryFor(
  lens: LensId,
  view: GraphView,
  evaluation: Evaluation,
  suggestion: ClassSuggestion | null = null,
): Summary {
  switch (lens) {
    case "load":
      return loadSummary(view, evaluation);
    case "cost":
      return costSummary(view, evaluation);
    case "bottlenecks":
      return bottleneckSummary(view, evaluation, suggestion);
    case "division":
      return divisionSummary(view, evaluation);
    case "access":
      return accessSummary(view, evaluation);
    case "security":
      return securitySummary(view);
  }
}
