/** A project's alerts: what is watched, where it goes, and what was raised. */
import { MOCK_MODE } from "../env";
import { jsonClient, type JsonClient } from "./json-client";
import { mockAlerts } from "./mock-alerts";
import type { components } from "./schema";

type S = components["schemas"];
export type Alerts = S["AlertsOut"];
export type AlertRule = S["AlertRuleOut"];
export type AlertKind = S["AlertKind"];
export type AlertChannel = S["AlertChannelOut"];
export type AlertChannelKind = S["AlertChannelKind"];
export type SavedChannel = S["AlertChannelSavedOut"];
export type Alert = S["AlertOut"];
export type AlertHistory = S["AlertHistoryOut"];
export type AlertDelivery = S["AlertDeliveryOut"];

export interface RuleInput {
  kind: AlertKind;
  /** Decimal text; null where the kind needs none. */
  amount: string | null;
  percent: boolean;
}
export type RulePatch = Partial<Pick<RuleInput, "amount" | "percent">> & { enabled?: boolean };

export interface ChannelInput {
  kind: AlertChannelKind;
  name: string;
  emails?: string[];
  url?: string;
}
export type ChannelPatch = Partial<Omit<ChannelInput, "kind">> & {
  enabled?: boolean;
  new_signing_key?: boolean;
};

export interface AlertsSource {
  alerts(projectId: string): Promise<Alerts>;
  history(projectId: string, before?: string): Promise<AlertHistory>;
  addRule(projectId: string, rule: RuleInput): Promise<AlertRule>;
  changeRule(ruleId: string, patch: RulePatch): Promise<AlertRule>;
  deleteRule(ruleId: string): Promise<void>;
  /** The answer holds a webhook's signing key, once. */
  addChannel(projectId: string, channel: ChannelInput): Promise<SavedChannel>;
  changeChannel(channelId: string, patch: ChannelPatch): Promise<SavedChannel>;
  deleteChannel(channelId: string): Promise<void>;
  /** Waits until the message arrived or was refused. */
  test(channelId: string): Promise<AlertDelivery[]>;
}

const enc = encodeURIComponent;

export function createHttpAlerts(client: JsonClient): AlertsSource {
  const call = async <T>(
    method: "GET" | "POST" | "PATCH" | "DELETE",
    path: string,
    options?: Parameters<JsonClient["send"]>[2],
  ): Promise<T> => (await client.send(method, path, options)).data as T;
  const home = (projectId: string) => `/projects/${enc(projectId)}/alerts`;
  return {
    alerts: (projectId) => call("GET", home(projectId)),
    history: (projectId, before) =>
      call("GET", `${home(projectId)}/history`, { query: { before } }),
    addRule: (projectId, body) => call("POST", `${home(projectId)}/rules`, { body }),
    changeRule: (id, body) => call("PATCH", `/alert-rules/${enc(id)}`, { body }),
    deleteRule: (id) => call("DELETE", `/alert-rules/${enc(id)}`),
    addChannel: (projectId, body) => call("POST", `${home(projectId)}/channels`, { body }),
    changeChannel: (id, body) => call("PATCH", `/alert-channels/${enc(id)}`, { body }),
    deleteChannel: (id) => call("DELETE", `/alert-channels/${enc(id)}`),
    test: (id) => call("POST", `/alert-channels/${enc(id)}/test`),
  };
}

let http: AlertsSource | null = null;

/** Mock mode answers from memory; otherwise the server does. */
export const alertsSource: AlertsSource = MOCK_MODE
  ? mockAlerts
  : new Proxy({} as AlertsSource, {
      get: (_t, name) => Reflect.get((http ??= createHttpAlerts(jsonClient())), name) as unknown,
    });
