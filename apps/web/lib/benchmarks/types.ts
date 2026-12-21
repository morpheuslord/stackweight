/**
 * Benchmark entries as the web app shows them. The shape follows the core package's
 * BenchmarkEntry (design section 10.3): a capacity per resource configuration and dimension,
 * always with a source. lib/api/benchmarks-source.ts maps the server's entries (generated
 * OpenAPI types) onto it and adds whether an entry is the library's or this project's.
 */

export type BenchmarkMethod = "vendor_documented" | "measured_public" | "derived" | "user_measured";

export type MatchValue = string | number | boolean;

export interface BenchmarkSource {
  title: string;
  /** Required for every method but `user_measured`. */
  url: string | null;
  /** ISO date the figure was read or measured. */
  retrieved: string;
}

export interface BenchmarkEntry {
  id: string;
  /** Keys a resource must equal: provider, type and attributes such as instance_class. */
  match: Record<string, MatchValue>;
  dimension: string;
  /** The figure in `unit`, or null when `formula` gives it. */
  capacity: number | null;
  formula: string | null;
  unit: string;
  scope: string;
  method: BenchmarkMethod;
  source: BenchmarkSource;
  conditions: string | null;
  notes: string | null;
  /** Shipped with the core package, or imported by this project. */
  scope_kind: "library" | "project";
}

export type BenchmarkTool = "pgbench" | "sysbench" | "k6" | "jmeter";

export interface BenchmarkImportInput {
  tool: BenchmarkTool;
  /** The tool's output as text: pgbench or sysbench stdout, k6 summary JSON, JMeter CSV. */
  output: string;
  /** The tested configuration; provider and type are required. */
  match: Record<string, string>;
  /** ISO date of the run. */
  retrieved: string;
}

export const TOOLS: { id: BenchmarkTool; label: string; accepts: string; hint: string }[] = [
  {
    id: "pgbench",
    label: "pgbench",
    accepts: ".txt,.log,text/plain",
    hint: "Standard output of a built-in script run (TPC-B, simple update or select only).",
  },
  {
    id: "sysbench",
    label: "sysbench",
    accepts: ".txt,.log,text/plain",
    hint: "Standard output of an OLTP run, with its SQL statistics block.",
  },
  {
    id: "k6",
    label: "k6",
    accepts: ".json,application/json",
    hint: "The summary JSON from --summary-export or handleSummary.",
  },
  {
    id: "jmeter",
    label: "JMeter",
    accepts: ".csv,.jtl,text/csv",
    hint: "A results file (.jtl as CSV) or a Summary Report saved as CSV.",
  },
];

export const METHOD_LABEL: Record<BenchmarkMethod, string> = {
  vendor_documented: "Vendor documented",
  measured_public: "Measured, public",
  derived: "Derived",
  user_measured: "Measured by this project",
};

/** The provider and resource type an entry applies to, and its other match keys. */
export function splitMatch(match: Record<string, MatchValue>): {
  provider: string | null;
  type: string | null;
  rest: [string, MatchValue][];
} {
  const { provider, type, ...rest } = match;
  return {
    provider: typeof provider === "string" ? provider : null,
    type: typeof type === "string" ? type : null,
    rest: Object.entries(rest),
  };
}

/** Same configuration and dimension: a project entry replaces the library entry. */
export function overrides(project: BenchmarkEntry, library: BenchmarkEntry): boolean {
  if (project.dimension !== library.dimension) return false;
  return Object.entries(library.match).every(([k, v]) => project.match[k] === v);
}
