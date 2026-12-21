import type { Diagnostic } from "@/lib/api/types";

/** A server diagnostic with the 1-based script line its path points at, when found. */
export interface LineDiagnostic extends Diagnostic {
  line: number | null;
}
