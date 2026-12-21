/**
 * Lets monaco-yaml start its worker on Monaco 0.55.
 *
 * monaco-yaml (through monaco-worker-manager 2.0) calls `monaco.editor.createWebWorker` with
 * the older options `{ moduleId, label, createData }`. Since 0.55 that function takes
 * `{ worker, host, keepIdleModels }`, and the adapter for the older options is only exported
 * from the full `editor.main` entry, which also loads every bundled language. Without the
 * adapter the worker is never created: Monaco falls back to the main thread, where no YAML
 * handlers exist, and schema checks, completion and hovers silently do nothing.
 *
 * This wraps `createWebWorker` the same way `editor.main` does: the worker comes from
 * `MonacoEnvironment.getWorker`, receives an "ignore" message that starts it, then its create
 * data.
 */

/** The options monaco-worker-manager passes. */
export interface LegacyWorkerOptions {
  label?: string;
  moduleId?: string;
  createData?: unknown;
  host?: Record<string, (...args: never[]) => unknown>;
  keepIdleModels?: boolean;
}

/** The options Monaco 0.55's `editor.createWebWorker` takes. */
export interface WorkerOptions {
  worker: Worker | Promise<Worker>;
  host?: Record<string, (...args: never[]) => unknown>;
  keepIdleModels?: boolean;
}

type GetWorker = (workerId: string, label: string) => Worker | Promise<Worker>;

/**
 * Returns a `createWebWorker` that accepts both option shapes.
 *
 * @param create - Monaco's own `editor.createWebWorker`.
 * @param getWorker - Returns the worker for a label, as `MonacoEnvironment.getWorker` does.
 */
export function legacyCreateWebWorker<R>(
  create: (opts: WorkerOptions) => R,
  getWorker: GetWorker,
): (opts: LegacyWorkerOptions | WorkerOptions) => R {
  return (opts) => {
    if ("worker" in opts) return create(opts);
    const worker = Promise.resolve(getWorker("workerMain.js", opts.label ?? "editor")).then((w) => {
      w.postMessage("ignore");
      w.postMessage(opts.createData);
      return w;
    });
    return create({ worker, host: opts.host, keepIdleModels: opts.keepIdleModels });
  };
}
