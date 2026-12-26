/**
 * The scan and workspace half of the HTTP source: scans, uploads with progress, the graph,
 * unknowns, scenarios (with If-Match on save), evaluation, compare and export.
 */
import {
  diffEvaluations,
  toClassSuggestion,
  toComparison,
  toEvaluation,
  toGraph,
  toScan,
  toScanFiles,
  toScans,
  toScenario,
  toSpec,
  toUnknowns,
} from "./adapters";
import { CSRF_COOKIE, CSRF_HEADER, readCookie, toProblem, unwrap, type ApiClient } from "./client";
import { ApiError, ScenarioConflictError } from "./errors";
import { scanEvents, toCalcProgress, type ScanEvent, type ScanStage } from "./sse";
import { toSweep } from "./load-adapter";
import type { ApiSource, EvaluateOptions, UploadPlace } from "./source";
import type { Scenario, ScenarioInput, Schema, UploadProgress } from "./types";

type ScenarioOut = Schema<"ScenarioOut">;

/**
 * openapi-fetch's Readable and Writable helpers do not resolve the recursive JSONValue
 * schemas, so answers here are read as the generated component types and bodies are passed
 * through `body()`. Paths, parameters and status handling stay typed.
 */
type Call = Promise<{ data?: unknown; error?: unknown; response: Response }>;
const read = <T>(call: Call): Promise<T> => unwrap(call) as Promise<T>;
const body = (value: unknown) => value as never;

/** Sends the archive and reports bytes sent. Resolves with the status and parsed body. */
export type UploadTransport = (
  url: string,
  file: File,
  headers: Record<string, string>,
  onBytes: (sent: number) => void,
) => Promise<{ status: number; body: unknown }>;

export interface WorkspaceOptions {
  baseUrl?: string;
  /** Replaced in tests. Used for the progress stream and exports. */
  fetch?: (request: Request) => Promise<Response>;
  upload?: UploadTransport;
  cookies?: () => string;
}

/** XMLHttpRequest, because fetch cannot report upload progress. */
export const xhrUpload: UploadTransport = (url, file, headers, onBytes) =>
  new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.withCredentials = true;
    for (const [k, v] of Object.entries(headers)) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => {
      onBytes(e.loaded);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        body = null;
      }
      resolve({ status: xhr.status, body });
    };
    xhr.onerror = () => {
      reject(new Error("the connection failed"));
    };
    xhr.send(file);
  });

/** The progress stages shown while a scan runs, with the server stages each one covers. */
const STAGES: { id: string; label: string; server: ScanStage[] }[] = [
  { id: "uploaded", label: "Uploaded", server: ["queued"] },
  { id: "extracted", label: "Extracted", server: ["extracting"] },
  { id: "parsing", label: "Parsing", server: ["parsing"] },
  { id: "graph", label: "Building graph", server: ["building_graph"] },
  { id: "evaluating", label: "Evaluating", server: ["evaluating"] },
];

/** Upload progress after a scan event: stages before the event's stage are done. */
export function applyScanEvent(p: UploadProgress, event: ScanEvent): UploadProgress {
  const at =
    event.stage === "done"
      ? STAGES.length
      : STAGES.findIndex((s) => s.server.includes(event.stage));
  if (at < 0) return p;
  return {
    ...p,
    calc: event.stage === "evaluating" ? toCalcProgress(event) : null,
    stages: STAGES.map((s, i) => ({
      id: s.id,
      label: s.label,
      state: i < at ? "done" : i === at ? "active" : "waiting",
    })),
  };
}

function freshProgress(file: File, scanNumber: number): UploadProgress {
  return {
    file_name: file.name,
    size_bytes: file.size,
    uploaded_bytes: 0,
    scan_number: scanNumber,
    started_at: new Date().toISOString(),
    stages: STAGES.map((s, i) => ({
      id: s.id,
      label: s.label,
      state: i === 0 ? "active" : "waiting",
    })),
  };
}

/**
 * Wait before opening an evaluation's progress stream: most evaluations answer sooner, and
 * those need no second connection.
 */
export const PROGRESS_STREAM_DELAY_MS = 300;

/** A random token naming one evaluation's progress stream (base64url, 24 characters). */
export function progressToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(18));
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  return btoa(text).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}

/**
 * Follows `url`'s progress events until `until` settles, opening the stream only when the
 * evaluation is still running after PROGRESS_STREAM_DELAY_MS. Stream errors are ignored:
 * progress is a nicety and the evaluation's own answer decides the outcome.
 */
async function followProgress(
  fetchImpl: (request: Request) => Promise<Response>,
  url: string,
  until: Promise<unknown>,
  onProgress: NonNullable<EvaluateOptions["onProgress"]>,
  onPartialSweep?: EvaluateOptions["onPartialSweep"],
): Promise<void> {
  const stop = new AbortController();
  const done = until.then(
    () => undefined,
    () => undefined,
  );
  void done.then(() => {
    stop.abort();
  });
  const ended = () => stop.signal.aborted;
  await Promise.race([done, new Promise((r) => setTimeout(r, PROGRESS_STREAM_DELAY_MS))]);
  if (ended()) return;
  try {
    for await (const event of scanEvents(fetchImpl, url, stop.signal)) {
      if (ended()) return;
      const calc = toCalcProgress(event);
      if (calc) onProgress(calc);
      if (event.sweep && onPartialSweep) {
        const partial = toSweep(event.sweep);
        if (partial) onPartialSweep(partial);
      }
    }
  } catch {
    // Aborted when the evaluation answered, or the stream failed; either way, stop quietly.
  }
}

function isScenarioOut(value: unknown): value is ScenarioOut {
  return Boolean(
    value && typeof value === "object" && "id" in value && "version" in value && "spec" in value,
  );
}

/** The upload's place in the history as a query string, or nothing. */
export function placeQuery(place: UploadPlace): string {
  const q = new URLSearchParams();
  if (place.branch) q.set("branch", place.branch);
  if (place.message) q.set("message", place.message);
  if (place.newHistory) q.set("new_history", "true");
  if (place.environment) q.set("environment", place.environment);
  const text = q.toString();
  return text ? `?${text}` : "";
}

export function createWorkspaceSource(
  client: ApiClient,
  options: WorkspaceOptions = {},
): Pick<
  ApiSource,
  | "scans"
  | "renameScan"
  | "deleteScan"
  | "scanFiles"
  | "scanFile"
  | "reviseScan"
  | "scanEnvironments"
  | "uploadEnvironments"
  | "uploadProgress"
  | "upload"
  | "graph"
  | "scenarios"
  | "createScenario"
  | "saveScenario"
  | "deleteScenario"
  | "evaluate"
  | "compare"
  | "exportScenario"
  | "unknowns"
  | "suggestClass"
> {
  const base = options.baseUrl ?? "";
  const fetchImpl = options.fetch ?? ((request: Request) => fetch(request));
  const send = options.upload ?? xhrUpload;
  const cookies =
    options.cookies ?? (() => (typeof document === "undefined" ? "" : document.cookie));
  /** The last content the server confirmed for each scenario, to tell saved from edited. */
  const stored = new Map<string, string>();

  const remember = (s: Scenario): Scenario => {
    stored.set(s.id, JSON.stringify(toSpec(s)));
    return s;
  };
  const isStored = (s: Scenario) => stored.get(s.id) === JSON.stringify(toSpec(s));

  const listScans = async (projectId: string) =>
    toScans(
      await read<Schema<"ScanOut">[]>(
        client.GET("/api/v1/projects/{project_id}/scans", {
          params: { path: { project_id: projectId } },
        }),
      ),
    );

  /** Posts an archive to one of the project's scan endpoints and returns the answer. */
  const sendZip = async <T>(
    projectId: string,
    path: string,
    file: File,
    onBytes: (sent: number) => void,
  ): Promise<T> => {
    const headers: Record<string, string> = {
      "Content-Type": "application/zip",
      Accept: "application/json",
    };
    const token = readCookie(cookies(), CSRF_COOKIE);
    if (token) headers[CSRF_HEADER] = token;
    let answer: { status: number; body: unknown };
    try {
      const url = `${base}/api/v1/projects/${encodeURIComponent(projectId)}/scans/${path}`;
      answer = await send(url, file, headers, onBytes);
    } catch (cause) {
      throw new ApiError({
        type: "about:blank",
        title: "Network error",
        status: 0,
        detail: `The upload did not reach the server (${cause instanceof Error ? cause.message : "network error"}). Check your connection and try again.`,
      });
    }
    if (answer.status < 200 || answer.status >= 300)
      throw new ApiError(toProblem(answer.status, answer.body));
    return answer.body as T;
  };

  const evaluateInline = async (
    scanId: string,
    scenarioId: string,
    input: ScenarioInput,
    options: EvaluateOptions = {},
  ) => {
    const token = options.onProgress ? progressToken() : undefined;
    const call = read<Schema<"EvaluationOut">>(
      client.POST("/api/v1/scans/{scan_id}/evaluate", {
        params: {
          path: { scan_id: scanId },
          query: {
            ...(options.sweep ? { sweep: true } : {}),
            ...(token ? { progress: token } : {}),
          },
        },
        body: body(toSpec(input)),
        ...(options.signal ? { signal: options.signal } : {}),
      }),
    );
    if (token && options.onProgress) {
      void followProgress(
        fetchImpl,
        `${base}/api/v1/evaluation-progress/${token}/events`,
        call,
        options.onProgress,
        options.onPartialSweep,
      );
    }
    return toEvaluation(await call, scenarioId, input.load_inputs.peak_factor ?? 1);
  };

  return {
    scans: listScans,

    renameScan: async (scanId, name) =>
      toScan(
        await read<Schema<"ScanOut">>(
          client.PATCH("/api/v1/scans/{scan_id}", {
            params: { path: { scan_id: scanId } },
            body: { name: name?.trim() ? name.trim() : null },
          }),
        ),
      ),

    deleteScan: async (scanId) => {
      await read(
        client.DELETE("/api/v1/scans/{scan_id}", { params: { path: { scan_id: scanId } } }),
      );
    },

    scanFiles: async (scanId) =>
      toScanFiles(
        await read<Schema<"ScanFilesOut">>(
          client.GET("/api/v1/scans/{scan_id}/files", { params: { path: { scan_id: scanId } } }),
        ),
      ),

    scanFile: async (scanId, path) =>
      (
        await read<Schema<"SourceFileContentOut">>(
          client.GET("/api/v1/scans/{scan_id}/files/content", {
            params: { path: { scan_id: scanId }, query: { path } },
          }),
        )
      ).content,

    reviseScan: async (scanId, revision) =>
      toScan(
        await read<Schema<"ScanOut">>(
          client.POST("/api/v1/scans/{scan_id}/revisions", {
            params: { path: { scan_id: scanId } },
            body: {
              changes: revision.changes,
              deleted: revision.deleted,
              name: revision.name?.trim() ? revision.name.trim() : null,
              ...(revision.environment === undefined ? {} : { environment: revision.environment }),
            },
          }),
        ),
      ),

    scanEnvironments: (scanId) =>
      read<Schema<"ScanEnvironmentsOut">>(
        client.GET("/api/v1/scans/{scan_id}/environments", {
          params: { path: { scan_id: scanId } },
        }),
      ),

    uploadEnvironments: (projectId, file) =>
      sendZip<Schema<"FoundEnvironmentOut">[]>(projectId, "environments", file, () => undefined),

    uploadProgress: () => Promise.resolve(null),

    upload: async (projectId, file, onProgress, place = {}) => {
      const scanNumber = Math.max(0, ...(await listScans(projectId)).map((s) => s.number)) + 1;
      let progress = freshProgress(file, scanNumber);
      onProgress(progress);
      const scan = await sendZip<Schema<"ScanOut">>(
        projectId,
        `upload${placeQuery(place)}`,
        file,
        (sent) => {
          progress = { ...progress, uploaded_bytes: Math.min(sent, file.size) };
          onProgress(progress);
        },
      );
      progress = {
        ...progress,
        uploaded_bytes: file.size,
        scan_id: scan.id,
        scan_number: typeof scan.number === "number" ? scan.number : progress.scan_number,
      };
      onProgress(progress);
      for await (const event of scanEvents(
        fetchImpl,
        `${base}/api/v1/scans/${encodeURIComponent(scan.id)}/events`,
      )) {
        if (event.stage === "failed") {
          throw new ApiError({
            type: "about:blank",
            title: "Scan failed",
            status: 422,
            detail: event.message || "The scan failed. Open the scan list for the reason.",
          });
        }
        progress = applyScanEvent(progress, event);
        onProgress(progress);
      }
      return progress;
    },

    graph: async (scanId) => {
      const params = { path: { scan_id: scanId } };
      const [graph, access] = await Promise.all([
        read<Schema<"GraphView">>(client.GET("/api/v1/scans/{scan_id}/graph", { params })),
        // The diagram is still useful without the access map, so its failure is not fatal.
        read<Schema<"AccessMap">>(client.GET("/api/v1/scans/{scan_id}/access", { params })).catch(
          () => null,
        ),
      ]);
      return toGraph(scanId, graph, access);
    },

    unknowns: async (scanId) =>
      toUnknowns(
        scanId,
        await read<Schema<"UnknownsView">>(
          client.GET("/api/v1/scans/{scan_id}/unknowns", {
            params: { path: { scan_id: scanId } },
          }),
        ),
      ),

    scenarios: async (scanId) =>
      (
        await read<ScenarioOut[]>(
          client.GET("/api/v1/scans/{scan_id}/scenarios", {
            params: { path: { scan_id: scanId } },
          }),
        )
      ).map((s) => remember(toScenario(s))),

    createScenario: async (scanId, name, input) =>
      remember(
        toScenario(
          await read<ScenarioOut>(
            client.POST("/api/v1/scans/{scan_id}/scenarios", {
              params: { path: { scan_id: scanId } },
              body: body({ name, spec: toSpec(input) }),
            }),
          ),
        ),
      ),

    saveScenario: async (scenario, input) => {
      const result = await client.PATCH("/api/v1/scenarios/{scenario_id}", {
        params: {
          path: { scenario_id: scenario.id },
          header: { "if-match": `"${scenario.version}"` },
        },
        body: body({ name: input.name, spec: toSpec(input) }),
      });
      if (result.response.status === 409) {
        const body = result.error as Record<string, unknown> | undefined;
        const problem = toProblem(409, body);
        if (body && isScenarioOut(body.current)) {
          throw new ScenarioConflictError(problem, remember(toScenario(body.current)));
        }
        throw new ApiError(problem);
      }
      return remember(toScenario(await read<ScenarioOut>(Promise.resolve(result))));
    },

    deleteScenario: async (scenarioId) => {
      await unwrap(
        client.DELETE("/api/v1/scenarios/{scenario_id}", {
          params: { path: { scenario_id: scenarioId } },
        }),
      );
      stored.delete(scenarioId);
    },

    evaluate: evaluateInline,

    suggestClass: async (scanId, input, address) =>
      toClassSuggestion(
        await read<Schema<"ClassSuggestion">>(
          client.POST("/api/v1/scans/{scan_id}/class-suggestion", {
            params: { path: { scan_id: scanId } },
            body: body({ address, scenario: toSpec(input) }),
          }),
        ),
      ),

    compare: async (scanId, a, b) => {
      const names = { base: a.name, other: b.name };
      if (isStored(a) && isStored(b)) {
        return toComparison(
          await read<Schema<"Comparison">>(
            client.GET("/api/v1/scenarios/{scenario_id}/compare", {
              params: { path: { scenario_id: a.id }, query: { with: b.id } },
            }),
          ),
          names,
        );
      }
      const [ea, eb] = await Promise.all([
        evaluateInline(scanId, a.id, a),
        evaluateInline(scanId, b.id, b),
      ]);
      return diffEvaluations(ea, eb, names);
    },

    exportScenario: async (scenarioId, format) => {
      let response: Response;
      try {
        response = await fetchImpl(
          new Request(
            `${base}/api/v1/scenarios/${encodeURIComponent(scenarioId)}/export?format=${format}`,
            {
              credentials: "same-origin",
              headers: { Accept: format === "csv" ? "text/csv" : "application/json" },
            },
          ),
        );
      } catch (cause) {
        throw new ApiError({
          type: "about:blank",
          title: "Network error",
          status: 0,
          detail: `The export did not download (${cause instanceof Error ? cause.message : "network error"}). Try again.`,
        });
      }
      if (!response.ok) {
        let body: unknown = null;
        try {
          body = await response.json();
        } catch {
          body = null;
        }
        throw new ApiError(toProblem(response.status, body));
      }
      return response.blob();
    },
  };
}
