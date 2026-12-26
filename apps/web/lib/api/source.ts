/**
 * The one place where queries reach data. Hooks in lib/api/hooks call `api`, never fetch.
 *
 * In mock mode (NEXT_PUBLIC_STACKWEIGHT_MOCK=1) `api` answers from fixtures. Otherwise it is
 * the HTTP source (http-source.ts and http-workspace.ts), which calls the server through the
 * openapi-fetch client and refuses what the server does not serve yet with ApiNotWiredError.
 */
import type { CalcProgress } from "../progress";
import { MOCK_MODE } from "../env";
import { createApiClient } from "./client";
import { createHttpSource } from "./http-source";
import { mockSource } from "./mock-source";
import type {
  AgentKey,
  AgentKeyScope,
  AuditEvent,
  AuditFilter,
  AuthConfig,
  ClassSuggestion,
  Comparison,
  CreatedAgentKey,
  DefinitionSet,
  Diagnostic,
  Evaluation,
  FoundEnvironment,
  Grant,
  GraphView,
  Invite,
  InviteAccepted,
  InviteCreated,
  LoginResult,
  Me,
  Member,
  Org,
  OrgDetail,
  OrgRole,
  OrgUpdate,
  Project,
  ProjectRole,
  ProjectSettings,
  ScanEnvironments,
  ScanFiles,
  ScanRevision,
  ScanSummary,
  Scenario,
  ScenarioInput,
  ServerAuditEvent,
  Session,
  Sweep,
  Team,
  TotpSetup,
  UnknownsView,
  UploadProgress,
} from "./types";

export interface EvaluateOptions {
  sweep?: boolean;
  onProgress?: (progress: CalcProgress) => void;
  /** With `sweep`: the sweep's first, coarse points, while the rest are computed. */
  onPartialSweep?: (sweep: Sweep) => void;
  signal?: AbortSignal;
}

/** Where an upload goes in the history. Without it: the next scan on the main branch. */
export interface UploadPlace {
  branch?: string;
  message?: string;
  /** Start a history of its own instead of following the branch's latest scan. */
  newHistory?: boolean;
  /** The environment to read the code for, such as "prod". */
  environment?: string;
}

export interface ApiSource {
  /* ---- Session and account ---- */
  authConfig(): Promise<AuthConfig>;
  /** `remember` asks for a persistent session ("Keep me signed in"). */
  login(email: string, password: string, remember?: boolean): Promise<LoginResult>;
  /**
   * The TOTP sign-in step. `mfaToken` comes from login; after single sign-on it is null and
   * the server reads the challenge from its own cookie. Accepts a recovery code too.
   */
  verifyTotp(mfaToken: string | null, code: string, remember?: boolean): Promise<Session>;
  /** Always resolves the same way, whether or not the address has an account. */
  requestPasswordReset(email: string): Promise<void>;
  /** Rejects with a 400 ApiError when the link is invalid, used or expired. */
  checkPasswordReset(token: string): Promise<void>;
  /** Sets the new password and ends every session of the account. */
  confirmPasswordReset(token: string, newPassword: string): Promise<void>;
  logout(): Promise<void>;
  me(): Promise<Me>;
  changePassword(currentPassword: string, newPassword: string): Promise<Session>;
  totpSetup(): Promise<TotpSetup>;
  totpConfirm(code: string): Promise<Session>;
  totpDisable(code: string): Promise<void>;
  /** Without `account`, the signed-in user joins; with it, a new account is created. */
  acceptInvite(
    token: string,
    account?: { password: string; display_name: string | null },
  ): Promise<InviteAccepted>;

  /* ---- Organisations ---- */
  orgs(): Promise<Org[]>;
  createOrg(name: string, slug: string): Promise<OrgDetail>;
  /** By slug, as it appears in the URL. */
  org(slug: string): Promise<OrgDetail>;
  updateOrg(orgId: string, patch: OrgUpdate): Promise<OrgDetail>;
  members(orgId: string): Promise<Member[]>;
  addMember(orgId: string, email: string, role: OrgRole): Promise<Member>;
  changeMemberRole(orgId: string, userId: string, role: OrgRole): Promise<Member>;
  removeMember(orgId: string, userId: string): Promise<void>;
  invites(orgId: string): Promise<Invite[]>;
  createInvite(orgId: string, email: string, role: OrgRole): Promise<InviteCreated>;
  withdrawInvite(orgId: string, inviteId: string): Promise<void>;
  /** A new link valid for 7 days (expired invitations too), emailed when mail is set up. */
  resendInvite(orgId: string, inviteId: string): Promise<InviteCreated>;
  teams(orgId: string): Promise<Team[]>;
  createTeam(orgId: string, name: string): Promise<Team>;
  renameTeam(teamId: string, name: string): Promise<Team>;
  deleteTeam(teamId: string): Promise<void>;
  addTeamMember(teamId: string, userId: string): Promise<Team>;
  removeTeamMember(teamId: string, userId: string): Promise<void>;
  orgAudit(orgId: string, filter: AuditFilter): Promise<ServerAuditEvent[]>;
  /** Every action name recorded in this organisation's log, for the filter. */
  orgAuditActions(orgId: string): Promise<string[]>;

  /* ---- Projects ---- */
  projects(org: string): Promise<Project[]>;
  createProject(orgId: string, name: string, slug: string): Promise<Project>;
  project(org: string, slug: string): Promise<Project>;
  /** Changes some project settings; keys left out keep their value. */
  updateProjectSettings(projectId: string, settings: Partial<ProjectSettings>): Promise<Project>;
  renameProject(projectId: string, name: string): Promise<Project>;
  /** Deletes the project with its scans, scenarios, definitions, uploads and agent keys. */
  deleteProject(projectId: string): Promise<void>;
  scans(projectId: string): Promise<ScanSummary[]>;
  /** Sets the scan's display name; null or blank goes back to "Scan #<number>". */
  renameScan(scanId: string, name: string | null): Promise<ScanSummary>;
  /** Deletes the scan with its scenarios, evaluations and kept upload. */
  deleteScan(scanId: string): Promise<void>;
  /** The files the parser reads, from the kept upload; agent scans have none. */
  scanFiles(scanId: string): Promise<ScanFiles>;
  /** One editable file's text. */
  scanFile(scanId: string, path: string): Promise<string>;
  /** Saves edited files as a new scan linked to this one, parsed and evaluated anew. */
  reviseScan(scanId: string, revision: ScanRevision): Promise<ScanSummary>;
  /** The environments the scan's code has values for, and the one it was read for. */
  scanEnvironments(scanId: string): Promise<ScanEnvironments>;
  /** The environments a zip can be read for. Nothing of it is kept. */
  uploadEnvironments(projectId: string, file: File): Promise<FoundEnvironment[]>;
  uploadProgress(projectId: string): Promise<UploadProgress | null>;
  /** Uploads a zip and reports byte progress, then the scan's stage events, until done. */
  upload(
    projectId: string,
    file: File,
    onProgress: (p: UploadProgress) => void,
    place?: UploadPlace,
  ): Promise<UploadProgress>;
  graph(scanId: string): Promise<GraphView>;
  scenarios(scanId: string): Promise<Scenario[]>;
  createScenario(scanId: string, name: string, input: ScenarioInput): Promise<Scenario>;
  /**
   * PATCH with If-Match set to `scenario.version`. Rejects with ScenarioConflictError (which
   * carries the server's copy) when someone else saved first.
   */
  saveScenario(scenario: Scenario, input: ScenarioInput): Promise<Scenario>;
  deleteScenario(scenarioId: string): Promise<void>;
  /**
   * Evaluates a scenario body without saving it. With `sweep` the load sweep is computed too
   * (slower). `onProgress` gets the server's progress reports while the evaluation runs.
   */
  evaluate(
    scanId: string,
    scenarioId: string,
    input: ScenarioInput,
    options?: EvaluateOptions,
  ): Promise<Evaluation>;
  compare(scanId: string, a: Scenario, b: Scenario): Promise<Comparison>;
  /**
   * A bigger class for one resource under the scenario as edited: the cheapest whose
   * utilisation stays under the target, the classes compared, or why there is none.
   */
  suggestClass(scanId: string, input: ScenarioInput, address: string): Promise<ClassSuggestion>;
  /** Line items as CSV, or the scenario and its evaluation as JSON, of the saved scenario. */
  exportScenario(scenarioId: string, format: "csv" | "json"): Promise<Blob>;
  unknowns(scanId: string): Promise<UnknownsView>;
  catalogOptions(type: string, attribute: string): Promise<string[]>;
  /** The project's default set, or its most recently changed one, or an empty unsaved set. */
  definitionSet(projectId: string): Promise<DefinitionSet>;
  /** With a scan, relation targets that match none of its resources are warnings. */
  validateDefinitions(yaml: string, scanId?: string): Promise<Diagnostic[]>;
  /**
   * Saves the script as the set's next version (PUT /definition-sets/{id}), or creates the
   * project's first set when `setId` is empty. `message` says what changed. `edited` is the
   * version the script was made from: when a newer one is there, the save is refused with code
   * `not_latest`.
   */
  saveDefinitions(
    projectId: string,
    setId: string,
    yaml: string,
    message?: string,
    edited?: number,
  ): Promise<DefinitionSet>;
  grants(projectId: string): Promise<Grant[]>;
  addGrant(projectId: string, subjectId: string, role: ProjectRole): Promise<Grant>;
  updateGrant(projectId: string, grantId: string, role: ProjectRole): Promise<Grant>;
  removeGrant(projectId: string, grantId: string): Promise<void>;
  directory(
    projectId: string,
  ): Promise<{ id: string; label: string; detail: string; subject_type: "user" | "team" }[]>;
  agentKeys(projectId: string): Promise<AgentKey[]>;
  /**
   * Expires after `expiresInDays` (1 to 365, the server's default is 90). `scopes` defaults to
   * sending scans only; `results.read` also lets the key read this project's results.
   */
  createAgentKey(
    projectId: string,
    name: string,
    expiresInDays?: number,
    scopes?: AgentKeyScope[],
  ): Promise<CreatedAgentKey>;
  revokeAgentKey(projectId: string, keyId: string): Promise<void>;
  /** A person's terminal goes on sending scans, and may change no project any more. */
  stopAgentChanges(projectId: string, keyId: string): Promise<void>;
  /** Recent audit events about this project; empty when the caller cannot read the log. */
  audit(projectId: string): Promise<AuditEvent[]>;
}

/**
 * A 401 on a signed-in screen means the session ended. A full page load (not a client-side
 * push) drops every cached answer, and replace keeps the dead page out of history.
 */
function signInAgain(): void {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/sign-in")) return;
  const next = window.location.pathname + window.location.search;
  window.location.replace(`/sign-in?next=${encodeURIComponent(next)}`);
}

export const api: ApiSource = MOCK_MODE
  ? mockSource
  : createHttpSource(createApiClient({ onUnauthorized: signInAgain }));
