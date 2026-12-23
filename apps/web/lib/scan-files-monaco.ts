/**
 * Monaco for scan source files: the app's own bundled copy (see definitions/monacoSetup.ts,
 * which sets the loader and the same-origin workers) with HCL and INI highlighting added.
 * Source files use their own model paths, so the definitions schema never applies to them.
 *
 * Import this module only in the browser: Monaco touches `window` when it loads.
 */
import "monaco-editor/esm/vs/basic-languages/hcl/hcl.contribution.js";
import "monaco-editor/esm/vs/basic-languages/ini/ini.contribution.js";
import { monaco } from "./definitions/monacoSetup";

/** The model path of a scan's file; never matches the definitions schema's file name. */
export function sourceModelPath(scanId: string, path: string): string {
  const safe = path
    .split("/")
    .map((p) => encodeURIComponent(p))
    .join("/");
  return `file:///scan-sources/${encodeURIComponent(scanId)}/${safe}`;
}

export { monaco };
