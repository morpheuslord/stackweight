/** The security map: whether it is on, the scans of the running cloud, and what they found. */
import { MOCK_MODE } from "../env";
import { type JsonClient, jsonClient } from "./json-client";
import { mockSecurity } from "./mock-security";
import type { Schema } from "./types";

export type SecurityState = Schema<"SecurityStateOut">;
export type CloudScan = Schema<"CloudScanOut">;
export type CloudSecurity = Schema<"CloudSecurity">;
export type SecurityMap = Schema<"SecurityMap">;
export type SecurityProblem = Schema<"SecurityProblem">;
export type Accepted = Schema<"Accepted">;
export type AcceptedProblem = Schema<"AcceptedProblem">;
export type Running = Schema<"Running">;

export interface SecuritySource {
  /** What stands for an environment: its own reading, or else the general one. */
  state(projectId: string, environment: string): Promise<SecurityState>;
  scans(projectId: string): Promise<CloudScan[]>;
  /** Answers at once; the scanner does the work. */
  start(projectId: string, environment: string): Promise<CloudScan>;
  cancel(projectId: string, cloudScanId: string): Promise<CloudScan>;
  /** The running cloud over the code of a scan. */
  map(scanId: string): Promise<SecurityMap>;
  forget(projectId: string): Promise<void>;
}

const enc = encodeURIComponent;
const of = (environment: string) => (environment ? `?environment=${enc(environment)}` : "");

export function createHttpSecurity(client: JsonClient): SecuritySource {
  const call = async <T>(method: "GET" | "POST" | "DELETE", path: string): Promise<T> =>
    (await client.send(method, path)).data as T;
  const home = (projectId: string) => `/projects/${enc(projectId)}`;
  return {
    state: (projectId, environment) => call("GET", `${home(projectId)}/security${of(environment)}`),
    scans: (projectId) => call("GET", `${home(projectId)}/security/scans`),
    start: (projectId, environment) =>
      call("POST", `${home(projectId)}/security/scans${of(environment)}`),
    cancel: (projectId, id) => call("POST", `${home(projectId)}/security/scans/${enc(id)}/cancel`),
    map: (scanId) => call("GET", `/scans/${enc(scanId)}/security`),
    forget: (projectId) => call("DELETE", `${home(projectId)}/live-cloud`),
  };
}

let http: SecuritySource | null = null;

/** Mock mode answers from memory; otherwise the server does. */
export const securitySource: SecuritySource = MOCK_MODE
  ? mockSecurity
  : new Proxy({} as SecuritySource, {
      get: (_t, name) => Reflect.get((http ??= createHttpSecurity(jsonClient())), name) as unknown,
    });
