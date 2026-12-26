/** Query keys, one place, so invalidation stays consistent. */
export const qk = {
  authConfig: ["auth", "config"] as const,
  me: ["auth", "me"] as const,
  orgs: ["orgs"] as const,
  org: (slug: string) => ["orgs", slug, "detail"] as const,
  members: (orgId: string) => ["org-admin", orgId, "members"] as const,
  invites: (orgId: string) => ["org-admin", orgId, "invites"] as const,
  teams: (orgId: string) => ["org-admin", orgId, "teams"] as const,
  orgAudit: (orgId: string, filter: unknown) => ["org-admin", orgId, "audit", filter] as const,
  projects: (org: string) => ["orgs", org, "projects"] as const,
  project: (org: string, slug: string) => ["orgs", org, "projects", slug] as const,
  scans: (projectId: string) => ["projects", projectId, "scans"] as const,
  upload: (projectId: string) => ["projects", projectId, "upload"] as const,
  graph: (scanId: string) => ["scans", scanId, "graph"] as const,
  scenarios: (scanId: string) => ["scans", scanId, "scenarios"] as const,
  evaluation: (scanId: string, scenarioId: string, input: unknown) =>
    ["scans", scanId, "evaluate", scenarioId, input] as const,
  sweep: (scanId: string, scenarioId: string, input: unknown) =>
    ["scans", scanId, "sweep", scenarioId, input] as const,
  compare: (scanId: string, a: string, b: string, inputs: unknown) =>
    ["scans", scanId, "compare", a, b, inputs] as const,
  unknowns: (scanId: string) => ["scans", scanId, "unknowns"] as const,
  scanEnvironments: (scanId: string) => ["scans", scanId, "environments"] as const,
  scanFiles: (scanId: string) => ["scans", scanId, "files"] as const,
  scanFile: (scanId: string, path: string) => ["scans", scanId, "files", path] as const,
  classSuggestion: (scanId: string, address: string, input: unknown) =>
    ["scans", scanId, "class-suggestion", address, input] as const,
  catalogOptions: (type: string, attribute: string) => ["catalog", type, attribute] as const,
  definitionSet: (projectId: string) => ["projects", projectId, "definitions"] as const,
  validate: (yaml: string, scanId: string) => ["definitions", "validate", scanId, yaml] as const,
  grants: (projectId: string) => ["projects", projectId, "grants"] as const,
  directory: (projectId: string) => ["projects", projectId, "directory"] as const,
  agentKeys: (projectId: string) => ["projects", projectId, "agent-keys"] as const,
  audit: (projectId: string) => ["projects", projectId, "audit"] as const,
};
