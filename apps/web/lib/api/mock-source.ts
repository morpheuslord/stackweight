/**
 * Fixture-backed ApiSource for mock mode. Answers come from lib/mocks with a short delay so
 * loading and pending states are visible. Nothing here talks to a server.
 */
import { parseDocument } from "yaml";
import { mockAgentKeys, mockAudit, mockDirectory, mockGrants } from "../mocks/access";
import { mockDefinitionSet } from "../mocks/definitions";
import { compareMock, evaluateMock } from "../mocks/engine";
import { mockGraph } from "../mocks/graph";
import {
  MOCK_PASSWORD,
  MOCK_TOTP,
  mockAuthConfig,
  mockMe,
  mockProjects,
  mockScans,
  mockUpload,
} from "../mocks/projects";
import { mockScenarios } from "../mocks/scenarios";
import { mockUnknowns } from "../mocks/unknowns";
import { ApiError } from "./errors";
import type { ApiSource } from "./source";
import type {
  AgentKey,
  CreatedAgentKey,
  Diagnostic,
  Grant,
  ScenarioInput,
  UploadProgress,
} from "./types";

const LATENCY = process.env.NODE_ENV === "test" ? 0 : 140;
const delay = <T>(value: T, ms = LATENCY): Promise<T> =>
  new Promise((resolve) =>
    setTimeout(() => {
      resolve(structuredClone(value));
    }, ms),
  );

const notFound = (what: string): ApiError =>
  new ApiError({
    type: "about:blank",
    title: "Not found",
    status: 404,
    detail: `${what} was not found.`,
  });

const keys: AgentKey[] = [...mockAgentKeys];
const grants: Grant[] = [...mockGrants];
let definitionSet = mockDefinitionSet;

const CATALOG_OPTIONS: Record<string, string[]> = {
  "aws_db_instance.instance_class": ["db.t3.medium", "db.m6g.large", "db.r6g.large"],
  "aws_instance.instance_type": ["t3.large", "t3.xlarge"],
};

function randomKey(): string {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(28));
  return `swk_7f3a_${Array.from(bytes, (b) => alphabet[b % alphabet.length] ?? "A").join("")}`;
}

function validate(yaml: string): Diagnostic[] {
  const doc = parseDocument(yaml);
  if (doc.errors.length) {
    return doc.errors.map((e) => ({
      path: "",
      severity: "error",
      message: e.message.split("\n")[0] ?? "YAML error",
    }));
  }
  const known = new Set(mockGraph.resources.map((r) => r.address.replace(/\[\d+\]$/, "[*]")));
  const out: Diagnostic[] = [];
  const js: unknown = doc.toJS({ maxAliasCount: 0 });
  const relations = (js as { relations?: unknown } | null)?.relations;
  if (Array.isArray(relations)) {
    relations.forEach((rel: unknown, i) => {
      const to = (rel as { to?: unknown }).to;
      if (
        typeof to === "string" &&
        !known.has(to) &&
        !mockGraph.resources.some((r) => r.address === to)
      ) {
        out.push({
          path: `relations[${i}].to`,
          severity: "warning",
          message: `relations[${i}].to matches no resource in Scan 14. The relation is kept and its demand shows as unserved.`,
        });
      }
    });
  }
  return out;
}

export const mockSource: ApiSource = {
  authConfig: () => delay(mockAuthConfig),
  login: async (email, password) => {
    await delay(null, LATENCY * 3);
    if (password !== MOCK_PASSWORD) {
      throw new ApiError({
        type: "about:blank",
        title: "Unauthorized",
        status: 401,
        detail: "Email or password is incorrect.",
      });
    }
    return email.startsWith("totp@")
      ? { status: "totp_required", challenge: "chl_mock" }
      : { status: "ok" };
  },
  verifyTotp: async (_challenge, code) => {
    await delay(null, LATENCY * 2);
    if (code !== MOCK_TOTP) {
      throw new ApiError({
        type: "about:blank",
        title: "Unauthorized",
        status: 401,
        detail: "That code did not match. Enter the current code from your authenticator app.",
      });
    }
  },
  me: () => delay(mockMe),
  projects: (org) =>
    delay(mockProjects.filter((p) => mockMe.orgs.find((o) => o.slug === org)?.id === p.org_id)),
  project: async (_org, slug) => {
    const p = mockProjects.find((x) => x.slug === slug);
    if (!p) throw notFound("The project");
    return delay(p);
  },
  scans: (projectId) => delay(projectId === "prj_7f3a" ? mockScans : []),
  uploadProgress: (projectId) => delay(projectId === "prj_7f3a" ? mockUpload : null),
  upload: async (_projectId, file, onProgress) => {
    const LIMIT = 200 * 1024 * 1024;
    if (file.size > LIMIT) {
      throw new ApiError({
        type: "about:blank",
        title: "Content too large",
        status: 413,
        detail: `This archive is ${String(Math.ceil(file.size / 1024 / 1024))} MiB and the limit is 200 MiB. Leave out build output and vendored modules, then upload again.`,
      });
    }
    const p: UploadProgress = {
      file_name: file.name,
      size_bytes: file.size,
      uploaded_bytes: 0,
      scan_number: 16,
      started_at: new Date().toISOString(),
      stages: [
        { id: "uploaded", label: "Uploaded", state: "active" },
        { id: "extracted", label: "Extracted", state: "waiting" },
        { id: "parsing", label: "Parsing", state: "waiting" },
        { id: "graph", label: "Building graph", state: "waiting" },
        { id: "evaluating", label: "Evaluating", state: "waiting" },
      ],
    };
    const step = LATENCY ? 90 : 0;
    for (let i = 1; i <= 8; i++) {
      await delay(null, step);
      onProgress({ ...p, uploaded_bytes: Math.round((file.size * i) / 8) });
    }
    p.uploaded_bytes = file.size;
    for (let i = 0; i < p.stages.length; i++) {
      p.stages = p.stages.map((s, j) => ({
        ...s,
        state: j <= i ? "done" : j === i + 1 ? "active" : "waiting",
      }));
      onProgress(structuredClone(p));
      await delay(null, step * 5);
    }
    return structuredClone(p);
  },
  graph: (scanId) =>
    scanId === mockGraph.scan_id ? delay(mockGraph) : Promise.reject(notFound("The scan")),
  scenarios: () => delay(mockScenarios),
  evaluate: (_scanId, scenarioId, input: ScenarioInput) =>
    delay(evaluateMock(input, scenarioId, mockGraph), LATENCY * 2),
  compare: (_scanId, a, b) =>
    delay(
      compareMock(evaluateMock(a, a.id, mockGraph), evaluateMock(b, b.id, mockGraph), [
        a.name,
        b.name,
      ]),
    ),
  unknowns: () => delay(mockUnknowns),
  catalogOptions: (type, attribute) => delay(CATALOG_OPTIONS[`${type}.${attribute}`] ?? []),
  definitionSet: () => delay(definitionSet),
  validateDefinitions: (yaml) => delay(validate(yaml)),
  saveDefinitions: (_setId, yaml) => {
    const next = (definitionSet.versions[0]?.version ?? 0) + 1;
    definitionSet = {
      ...definitionSet,
      source_yaml: yaml,
      versions: [
        {
          id: `dsv_${String(next)}`,
          version: next,
          created_at: new Date().toISOString(),
          created_by: "CJ",
        },
        ...definitionSet.versions,
      ],
    };
    return delay(definitionSet);
  },
  grants: () => delay(grants),
  addGrant: async (_projectId, subjectId, role) => {
    const subject = mockDirectory.find((d) => d.id === subjectId);
    if (!subject) throw notFound("That person or team");
    const grant: Grant = {
      id: `g_${subjectId}`,
      subject_type: subject.subject_type,
      label: subject.label,
      detail: subject.detail,
      role,
      implicit: false,
      granted_at: new Date().toISOString(),
      granted_by: "CJ",
    };
    grants.push(grant);
    return delay(grant);
  },
  updateGrant: async (_projectId, grantId, role) => {
    const g = grants.find((x) => x.id === grantId);
    if (!g || g.implicit) throw notFound("That grant");
    g.role = role;
    return delay(g);
  },
  removeGrant: async (_projectId, grantId) => {
    const i = grants.findIndex((x) => x.id === grantId && !x.implicit);
    if (i >= 0) grants.splice(i, 1);
    await delay(null);
  },
  directory: () => delay(mockDirectory.filter((d) => !grants.some((g) => g.id === `g_${d.id}`))),
  agentKeys: () => delay(keys),
  createAgentKey: async (_projectId, name) => {
    const key = randomKey();
    const created: CreatedAgentKey = {
      id: `k_${String(keys.length + 1)}`,
      name,
      prefix: key.slice(0, 12),
      key,
      expires_at: new Date(Date.now() + 90 * 86_400_000).toISOString(),
      revoked_at: null,
      last_used_at: null,
      last_used_ip: null,
      created_by: "CJ",
    };
    const { key: _secret, ...stored } = created;
    keys.splice(1, 0, stored);
    return delay(created);
  },
  revokeAgentKey: async (_projectId, keyId) => {
    const k = keys.find((x) => x.id === keyId);
    if (k) k.revoked_at = new Date().toISOString();
    await delay(null);
  },
  audit: () => delay(mockAudit),
};
