/**
 * Source file paths, checked the way the server checks them before it builds a revision.
 * The server checks again; this only gives an answer while typing.
 */

const SUFFIXES = [
  ".tf",
  ".tf.json",
  ".tfvars",
  ".tfvars.json",
  ".yml",
  ".yaml",
  ".json",
  ".ini",
  ".cfg",
  ".template",
  ".bicep",
  ".bicepparam",
  ".tpl",
  ".toml",
  ".hcl",
  ".gotmpl",
];
const EXTENSIONLESS_DIRS = new Set([
  "inventory",
  "inventories",
  "environments",
  "group_vars",
  "host_vars",
]);
const EXTENSIONLESS_NAMES = new Set(["Kustomization", ".helmignore"]);
const MAX_PATH = 400;
const MAX_SEGMENT = 255;

/** Why `path` cannot hold a source file, or null when it can. */
export function sourcePathProblem(path: string): string | null {
  if (!path || path.length > MAX_PATH) return "Give a path of up to 400 characters.";
  // Control and format characters (C0, DEL, C1, bidi and zero-width marks).
  if (/[\\\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/.test(path))
    return "Use / between folders, without control characters.";
  if (path.startsWith("/") || /^[A-Za-z]:/.test(path)) return "Use a path inside the stack.";
  const parts = path.split("/");
  if (parts.some((p) => p === "" || p === "." || p === ".."))
    return "Leave out empty, '.' and '..' folder names.";
  if (parts.some((p) => p.length > MAX_SEGMENT)) return "A name in the path is too long.";
  const name = parts[parts.length - 1] ?? "";
  const lower = name.toLowerCase();
  const known = SUFFIXES.some((s) => lower.endsWith(s));
  const inVarsDir =
    !name.includes(".") && parts.slice(0, -1).some((p) => EXTENSIONLESS_DIRS.has(p));
  if (!known && !inVarsDir && !EXTENSIONLESS_NAMES.has(name))
    return "The parsers read .tf, .tfvars, .yml, .yaml, .json, .template, .bicep, .bicepparam, .tpl, .ini, .cfg, .toml, .hcl and .gotmpl files, Kustomization, .helmignore, and files under inventory, group_vars or host_vars.";
  return null;
}

/** Monaco's language for a file, by its name. */
export function languageOf(path: string): string {
  const lower = path.toLowerCase();
  if (lower.endsWith(".json")) return "json";
  if (lower.endsWith(".yml") || lower.endsWith(".yaml")) return "yaml";
  if (lower.endsWith(".ini") || lower.endsWith(".cfg")) return "ini";
  if (lower.endsWith(".tf") || lower.endsWith(".tfvars")) return "hcl";
  return "plaintext";
}

export interface TreeNode {
  name: string;
  /** The file's path; folders have none. */
  path: string | null;
  children: TreeNode[];
}

/** Folders first, then files, each sorted by name. */
export function fileTree(paths: string[]): TreeNode[] {
  const root: TreeNode = { name: "", path: null, children: [] };
  for (const path of paths) {
    const parts = path.split("/");
    let node = root;
    parts.forEach((part, i) => {
      const leaf = i === parts.length - 1;
      let next = node.children.find((c) => c.name === part && (c.path === null) === !leaf);
      if (!next) {
        next = { name: part, path: leaf ? path : null, children: [] };
        node.children.push(next);
      }
      node = next;
    });
  }
  const sort = (nodes: TreeNode[]): TreeNode[] =>
    nodes
      .map((n) => ({ ...n, children: sort(n.children) }))
      .sort((a, b) =>
        a.path === null && b.path !== null
          ? -1
          : a.path !== null && b.path === null
            ? 1
            : a.name.localeCompare(b.name),
      );
  return sort(root.children);
}
