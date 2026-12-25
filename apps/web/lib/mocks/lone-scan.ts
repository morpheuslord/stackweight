import type { ScanPlace, ScanSummary } from "../api/types";

/** A scan of another sample project: one line on main, without a stored history. */
export const lone = (
  scan: Omit<ScanSummary, keyof ScanPlace | "name" | "parent_id" | "error">,
): ScanSummary => ({
  ...scan,
  name: null,
  parent_id: null,
  error: null,
  short_id: "",
  message: null,
  branch: "main",
  parents: [],
  tags: [],
  live: false,
  author: { name: scan.created_by, kind: scan.source === "agent" ? "agent" : "user" },
  deployments: [],
  holds_users: null,
  needs_users: null,
  counts: null,
  base_framework: "terraform",
});
