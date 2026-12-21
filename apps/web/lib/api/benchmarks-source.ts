/**
 * Where the benchmarks screen gets its data. Over HTTP it reads the server's library
 * (`GET /benchmarks`) and the project's imported entries (`GET /projects/{id}/benchmarks`),
 * imports a run with `POST /projects/{id}/benchmarks/import` and removes one with `DELETE`.
 * A preview reads the output in the browser first, since the server stores on import. Mock
 * mode answers from the core library's entries.
 */
import type { BenchmarkEntry, BenchmarkImportInput, MatchValue } from "../benchmarks/types";
import { readBenchmarkOutput } from "../benchmarks/read-output";
import { MOCK_MODE } from "../env";
import { libraryFixture, projectFixture } from "../mocks/benchmarks";
import { unwrap, type ApiClient } from "./client";
import { ApiError } from "./errors";
import { delay } from "./mock-account";
import { sideClient } from "./side-client";
import type { Schema } from "./types";

type ServerEntry = Schema<"BenchmarkEntry">;

export interface BenchmarkSource {
  /** The shipped library, every provider and dimension. */
  library(): Promise<BenchmarkEntry[]>;
  /** Entries this project imported; they replace library entries for the same configuration. */
  projectEntries(projectId: string): Promise<BenchmarkEntry[]>;
  /** Reads a run without saving it, so the person can check the figures first. */
  previewImport(projectId: string, input: BenchmarkImportInput): Promise<BenchmarkEntry[]>;
  saveImport(projectId: string, input: BenchmarkImportInput): Promise<BenchmarkEntry[]>;
  removeProjectEntry(projectId: string, entryId: string): Promise<void>;
}

function readOrProblem(input: BenchmarkImportInput): BenchmarkEntry[] {
  try {
    return readBenchmarkOutput(input);
  } catch (error) {
    throw new ApiError({
      type: "about:blank",
      title: "Could not read the output",
      status: 422,
      detail: error instanceof Error ? error.message : "The output could not be read.",
    });
  }
}

export function createMockBenchmarkSource(): BenchmarkSource {
  let project = [...projectFixture];
  return {
    library: () => delay(libraryFixture),
    projectEntries: () => delay(project),
    previewImport: (_id, input) => delay(readOrProblem(input)),
    saveImport: (_id, input) => {
      const added = readOrProblem(input);
      const ids = new Set(added.map((e) => e.id));
      project = [...project.filter((e) => !ids.has(e.id)), ...added];
      return delay(added);
    },
    removeProjectEntry: (_id, entryId) => {
      project = project.filter((e) => e.id !== entryId);
      return delay(undefined);
    },
  };
}

function matchOf(match: ServerEntry["match"]): Record<string, MatchValue> {
  const out: Record<string, MatchValue> = {};
  for (const [key, value] of Object.entries(match)) {
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean")
      out[key] = value;
  }
  return out;
}

/** The server's entry as the screen's, marked as the library's or this project's. */
export function toBenchmarkEntry(
  e: ServerEntry,
  scopeKind: BenchmarkEntry["scope_kind"],
): BenchmarkEntry {
  return {
    id: e.id,
    match: matchOf(e.match),
    dimension: e.dimension,
    capacity: e.capacity ?? null,
    formula: e.formula ?? null,
    unit: e.unit,
    scope: e.scope,
    method: e.method,
    source: { title: e.source.title, url: e.source.url ?? null, retrieved: e.source.retrieved },
    conditions: e.conditions ?? null,
    notes: e.notes ?? null,
    scope_kind: scopeKind,
  };
}

/** The import form's fields as the multipart body the server reads. */
export function importForm(input: BenchmarkImportInput): FormData {
  const form = new FormData();
  form.append("file", new Blob([input.output], { type: "text/plain" }), `${input.tool}-output`);
  form.append("tool", input.tool);
  form.append("match", JSON.stringify(input.match));
  if (input.retrieved) form.append("retrieved", input.retrieved);
  return form;
}

export function createHttpBenchmarkSource(client: () => ApiClient): BenchmarkSource {
  return {
    library: async () =>
      (await unwrap(client().GET("/api/v1/benchmarks"))).map((e) => toBenchmarkEntry(e, "library")),
    projectEntries: async (projectId) =>
      (
        await unwrap(
          client().GET("/api/v1/projects/{project_id}/benchmarks", {
            params: { path: { project_id: projectId } },
          }),
        )
      )
        .filter((item) => item.scope === "project")
        .map((item) => toBenchmarkEntry(item.entry, "project")),
    previewImport: (_id, input) => {
      try {
        return Promise.resolve(readOrProblem(input));
      } catch (error) {
        return Promise.reject(error instanceof Error ? error : new Error(String(error)));
      }
    },
    saveImport: async (projectId, input) => {
      const out = await unwrap(
        client().POST("/api/v1/projects/{project_id}/benchmarks/import", {
          params: { path: { project_id: projectId } },
          body: {
            file: input.output,
            tool: input.tool,
            match: JSON.stringify(input.match),
            retrieved: input.retrieved || null,
          },
          bodySerializer: () => importForm(input),
        }),
      );
      return out.entries.map((e) => toBenchmarkEntry(e, "project"));
    },
    removeProjectEntry: async (projectId, entryId) => {
      await unwrap(
        client().DELETE("/api/v1/projects/{project_id}/benchmarks/{entry_id}", {
          params: { path: { project_id: projectId, entry_id: entryId } },
        }),
      );
    },
  };
}

export const benchmarks: BenchmarkSource = MOCK_MODE
  ? createMockBenchmarkSource()
  : createHttpBenchmarkSource(sideClient);
