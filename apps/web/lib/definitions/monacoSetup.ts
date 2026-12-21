/**
 * Loads Monaco for the definitions script from the app's own bundle and configures YAML.
 *
 * - No CDN: `loader.config({ monaco })` hands @monaco-editor/react this bundled copy, so its
 *   loader never adds a script tag, which the nonce-based CSP would refuse anyway.
 * - Workers are separate bundles served from the same origin (/_next/static), which
 *   `worker-src 'self'` allows. The bundler starts them as classic workers.
 * - Only the editor core and the YAML language are imported, not every bundled language.
 * - monaco-yaml's worker is started through an adapter for Monaco 0.55 (legacyWorker.ts).
 * - monaco-yaml checks the script against schema.json, generated from the core Pydantic models
 *   (`stackweight schema export-definitions`). The schema is passed inline; the editor never
 *   fetches schemas.
 *
 * Import this module only in the browser: Monaco touches `window` when it loads.
 */
import { loader } from "@monaco-editor/react";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js";
import * as monaco from "monaco-editor/esm/vs/editor/edcore.main.js";
import { configureMonacoYaml } from "monaco-yaml";
import { legacyCreateWebWorker } from "./legacyWorker";
import schema from "./schema.json";

/** The script's model path. The YAML schema is matched to this file name. */
export const SCRIPT_MODEL_PATH = "file:///stackweight/definitions.yaml";

function getWorker(_workerId: string, label: string): Worker {
  if (label === "yaml") {
    return new Worker(new URL("./workers/yaml.worker.ts", import.meta.url), { name: "yaml" });
  }
  return new Worker(new URL("./workers/editor.worker.ts", import.meta.url), { name: "editor" });
}

globalThis.MonacoEnvironment = { getWorker };

// monaco-yaml starts its worker with options Monaco 0.55 no longer reads; see legacyWorker.ts.
const yamlMonaco = {
  ...monaco,
  editor: {
    ...monaco.editor,
    createWebWorker: legacyCreateWebWorker(monaco.editor.createWebWorker, getWorker),
  },
} as typeof monaco;

configureMonacoYaml(yamlMonaco, {
  enableSchemaRequest: false,
  validate: true,
  hover: true,
  completion: true,
  schemas: [{ uri: schema.$id, fileMatch: ["**/stackweight/definitions.yaml"], schema }],
});

loader.config({ monaco });

export { monaco };
