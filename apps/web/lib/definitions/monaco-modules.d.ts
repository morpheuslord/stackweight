// Deep imports of monaco-editor that ship without their own type declarations. The editor
// core is imported without the bundled languages so only YAML is loaded.
declare module "monaco-editor/esm/vs/editor/edcore.main.js" {
  export * from "monaco-editor";
}
declare module "monaco-editor/esm/vs/editor/editor.worker.js";
// @monaco-editor/react's types import this path without an extension, which monaco-editor's
// package exports do not resolve; point it at the package's own types.
declare module "monaco-editor/esm/vs/editor/editor.api" {
  export * from "monaco-editor";
}
