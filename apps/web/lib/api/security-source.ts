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
export type CloudSignIns = Schema<"CloudSignInsOut">;
export type CloudSignIn = Schema<"CloudSignInOut">;
export type NewSignIn = Schema<"CloudSignInIn">;
export type Cloud = CloudSignIn["cloud"];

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
  /** How the clouds are signed in to for an environment, without the keys. */
  signIns(projectId: string, environment: string): Promise<CloudSignIns>;
  saveSignIn(projectId: string, environment: string, signIn: NewSignIn): Promise<CloudSignIn>;
  forgetSignIn(projectId: string, environment: string, cloud: Cloud): Promise<void>;
}

const enc = encodeURIComponent;
const of = (environment: string) => (environment ? `?environment=${enc(environment)}` : "");

export function createHttpSecurity(client: JsonClient): SecuritySource {
  const call = async <T>(
    method: "GET" | "POST" | "PUT" | "DELETE",
    path: string,
    body?: unknown,
  ): Promise<T> => (await client.send(method, path, body === undefined ? {} : { body })).data as T;
  const home = (projectId: string) => `/projects/${enc(projectId)}`;
  return {
    state: (projectId, environment) => call("GET", `${home(projectId)}/security${of(environment)}`),
    scans: (projectId) => call("GET", `${home(projectId)}/security/scans`),
    start: (projectId, environment) =>
      call("POST", `${home(projectId)}/security/scans${of(environment)}`),
    cancel: (projectId, id) => call("POST", `${home(projectId)}/security/scans/${enc(id)}/cancel`),
    map: (scanId) => call("GET", `/scans/${enc(scanId)}/security`),
    forget: (projectId) => call("DELETE", `${home(projectId)}/live-cloud`),
    signIns: (projectId, environment) =>
      call("GET", `${home(projectId)}/cloud-sign-ins${of(environment)}`),
    saveSignIn: (projectId, environment, signIn) =>
      call("PUT", `${home(projectId)}/cloud-sign-ins${of(environment)}`, signIn),
    forgetSignIn: (projectId, environment, cloud) =>
      call("DELETE", `${home(projectId)}/cloud-sign-ins/${cloud}${of(environment)}`),
  };
}

let http: SecuritySource | null = null;

/** Mock mode answers from memory; otherwise the server does. */
export const securitySource: SecuritySource = MOCK_MODE
  ? mockSecurity
  : new Proxy({} as SecuritySource, {
      get: (_t, name) => Reflect.get((http ??= createHttpSecurity(jsonClient())), name) as unknown,
    });
