/**
 * Where the benchmarks screen gets its data. The server does not serve `GET /benchmarks` or
 * `POST /projects/{id}/benchmarks/import` yet, so over HTTP every call rejects with
 * ApiNotWiredError; mock mode answers from the core library's entries and reads tool output
 * in the browser.
 */
import type { BenchmarkEntry, BenchmarkImportInput } from "../benchmarks/types";
import { MOCK_MODE } from "../env";
import { readBenchmarkOutput } from "../mocks/benchmark-import";
import { libraryFixture, projectFixture } from "../mocks/benchmarks";
import { ApiError, ApiNotWiredError } from "./errors";
import { delay } from "./mock-account";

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

const notWired = (operation: string) => Promise.reject(new ApiNotWiredError(operation));

export const httpBenchmarkSource: BenchmarkSource = {
  library: () => notWired("the benchmark library (GET /benchmarks)"),
  projectEntries: () => notWired("project benchmark entries"),
  previewImport: () => notWired("benchmark imports"),
  saveImport: () => notWired("benchmark imports"),
  removeProjectEntry: () => notWired("project benchmark entries"),
};

export const benchmarks: BenchmarkSource = MOCK_MODE
  ? createMockBenchmarkSource()
  : httpBenchmarkSource;
