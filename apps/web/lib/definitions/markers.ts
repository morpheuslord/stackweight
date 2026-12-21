import type { LineDiagnostic } from "./lineDiagnostic";

/** A Monaco marker before its severity is mapped to Monaco's MarkerSeverity enum. */
export interface ProblemMarker {
  severity: "error" | "warning";
  message: string;
  source: string;
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
}

/**
 * Server diagnostics as Monaco markers: each one underlines the whole line its path points at.
 * Diagnostics without a line (a path that is not in the script) stay in the problems list only.
 *
 * @param lineLength - Length of a 1-based line, so the underline covers its text.
 */
export function toMarkers(
  diagnostics: LineDiagnostic[],
  lineLength: (line: number) => number,
): ProblemMarker[] {
  return diagnostics.flatMap((d) =>
    d.line === null
      ? []
      : [
          {
            severity: d.severity,
            message: d.path ? `${d.message} (${d.path})` : d.message,
            source: "stackweight",
            startLineNumber: d.line,
            startColumn: 1,
            endLineNumber: d.line,
            endColumn: Math.max(2, lineLength(d.line) + 1),
          },
        ],
  );
}
