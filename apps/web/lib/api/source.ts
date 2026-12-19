/**
 * The one place where queries reach data. Hooks in lib/api/hooks call `api`, never fetch.
 * Today `api` is the fixture-backed mock source (mock mode) or a source that refuses every
 * call. When the server publishes its OpenAPI document, an openapi-fetch implementation of
 * ApiSource replaces `notWired` here and nothing else changes.
 */
import { MOCK_MODE } from "../env";
import { ApiNotWiredError } from "./errors";
import { mockSource } from "./mock-source";
import type {
  AgentKey,
  AuditEvent,
  AuthConfig,
  Comparison,
  CreatedAgentKey,
  DefinitionSet,
  Diagnostic,
  Evaluation,
  Grant,
  GraphView,
  LoginResult,
  Me,
  Project,
  ProjectRole,
  Scenario,
  ScenarioInput,
  ScanSummary,
  UnknownsView,
  UploadProgress,
} from "./types";

export interface ApiSource {
  authConfig(): Promise<AuthConfig>;
  login(email: string, password: string): Promise<LoginResult>;
  verifyTotp(challenge: string, code: string): Promise<void>;
  me(): Promise<Me>;
  projects(org: string): Promise<Project[]>;
  project(org: string, slug: string): Promise<Project>;
  scans(projectId: string): Promise<ScanSummary[]>;
  uploadProgress(projectId: string): Promise<UploadProgress | null>;
  /** Uploads a zip and reports byte progress, then the scan's stage events, until done. */
  upload(
    projectId: string,
    file: File,
    onProgress: (p: UploadProgress) => void,
  ): Promise<UploadProgress>;
  graph(scanId: string): Promise<GraphView>;
  scenarios(scanId: string): Promise<Scenario[]>;
  evaluate(scanId: string, scenarioId: string, input: ScenarioInput): Promise<Evaluation>;
  compare(scanId: string, a: Scenario, b: Scenario): Promise<Comparison>;
  unknowns(scanId: string): Promise<UnknownsView>;
  catalogOptions(type: string, attribute: string): Promise<string[]>;
  definitionSet(projectId: string): Promise<DefinitionSet>;
  validateDefinitions(yaml: string): Promise<Diagnostic[]>;
  /** PUT /definition-sets/{id}: saves the script as a new version. */
  saveDefinitions(setId: string, yaml: string): Promise<DefinitionSet>;
  grants(projectId: string): Promise<Grant[]>;
  addGrant(projectId: string, subjectId: string, role: ProjectRole): Promise<Grant>;
  updateGrant(projectId: string, grantId: string, role: ProjectRole): Promise<Grant>;
  removeGrant(projectId: string, grantId: string): Promise<void>;
  directory(
    projectId: string,
  ): Promise<{ id: string; label: string; detail: string; subject_type: "user" | "team" }[]>;
  agentKeys(projectId: string): Promise<AgentKey[]>;
  createAgentKey(projectId: string, name: string): Promise<CreatedAgentKey>;
  revokeAgentKey(projectId: string, keyId: string): Promise<void>;
  audit(projectId: string): Promise<AuditEvent[]>;
}

const notWired = new Proxy({} as ApiSource, {
  get: (_target, operation) => () => Promise.reject(new ApiNotWiredError(String(operation))),
});

export const api: ApiSource = MOCK_MODE ? mockSource : notWired;
