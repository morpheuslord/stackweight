/** Alerts in memory for mock mode: a budget that is passed, and two that are kept. */
import type {
  Alert,
  AlertChannel,
  AlertDelivery,
  AlertKind,
  AlertRule,
  AlertsSource,
} from "./alerts-source";
import { delay, problem } from "./mock-account";

const PROJECT = "prj_7f3a";

function rule(id: string, kind: AlertKind, amount: string | null, percent = false): AlertRule {
  return {
    id,
    kind,
    amount,
    percent,
    enabled: true,
    created_at: "2026-12-01T09:00:00Z",
    open_since: null,
    open_title: null,
  };
}

const rules: AlertRule[] = [
  {
    ...rule("rule_budget", "budget", "1400"),
    open_since: "2026-12-24T18:41:00Z",
    open_title: "Over the budget: $1,449 a month, and $1,400 is planned",
  },
  rule("rule_rise", "cost_rise", "10", true),
  rule("rule_users", "users", null),
];

const channels: AlertChannel[] = [
  {
    id: "chn_slack",
    kind: "slack",
    name: "#platform",
    emails: [],
    host: "hooks.slack.com",
    enabled: true,
    created_at: "2026-12-01T09:00:00Z",
  },
  {
    id: "chn_mail",
    kind: "email",
    name: "Whoever is on call",
    emails: ["mira@atlas.dev", "jonas@atlas.dev"],
    host: null,
    enabled: true,
    created_at: "2026-12-01T09:05:00Z",
  },
];

function delivery(
  id: string,
  channel: string,
  receiver: string,
  more: Partial<AlertDelivery> = {},
): AlertDelivery {
  return {
    id,
    channel,
    receiver,
    moment: "opened",
    status: "sent",
    attempts: 1,
    created_at: "2026-12-24T18:41:00Z",
    sent_at: "2026-12-24T18:41:06Z",
    next_try_at: null,
    error: null,
    ...more,
  };
}

const raised: Alert[] = [
  {
    id: "alr_1",
    kind: "budget",
    title: "Over the budget: $1,449 a month, and $1,400 is planned",
    detail: "Scan 14, A third API server. +$76, mostly api-3 added.",
    ending: null,
    scan_id: "scan_14",
    scan_number: 14,
    opened_at: "2026-12-24T18:41:00Z",
    closed_at: null,
    deliveries: [
      delivery("dlv_1", "#platform", "hooks.slack.com"),
      delivery("dlv_2", "Whoever is on call", "mira@atlas.dev"),
      delivery("dlv_3", "Whoever is on call", "jonas@atlas.dev", {
        status: "pending",
        attempts: 2,
        sent_at: null,
        next_try_at: "2026-12-24T18:43:36Z",
        error: "The mail server did not take it.",
      }),
    ],
  },
  {
    id: "alr_2",
    kind: "first_limit",
    title: "Another part breaks first: db primary, connections",
    detail: "It was api, CPU. db primary is 82% full at the peak. Load definition v3.",
    ending: "api, CPU breaks first again, as before.",
    scan_id: "scan_12",
    scan_number: 12,
    opened_at: "2026-12-18T08:12:00Z",
    closed_at: "2026-12-19T10:02:00Z",
    deliveries: [
      delivery("dlv_4", "#platform", "hooks.slack.com"),
      delivery("dlv_5", "#platform", "hooks.slack.com", { moment: "closed" }),
    ],
  },
];

let made = 0;
const next = (prefix: string) => `${prefix}_new_${String(++made)}`;

function find<T extends { id: string }>(list: T[], id: string, what: string): T {
  const found = list.find((x) => x.id === id);
  if (!found) throw problem(404, "Not Found", `${what} was not found.`);
  return found;
}

function remove(list: { id: string }[], id: string) {
  const at = list.findIndex((x) => x.id === id);
  if (at >= 0) list.splice(at, 1);
}

const key = () => `whsec_mock${String(++made).padStart(4, "0")}Vb3kq9Zt1LxYw7RfPnQe5CgHs2`;

export const mockAlerts: AlertsSource = {
  alerts: (projectId) =>
    delay({
      rules: projectId === PROJECT ? rules.map((r) => ({ ...r })) : [],
      channels: projectId === PROJECT ? channels.map((c) => ({ ...c })) : [],
      can_change: true,
      mail: true,
    }),
  history: (projectId) =>
    delay({ alerts: projectId === PROJECT ? raised.map((a) => ({ ...a })) : [], next: null }),
  addRule: (_projectId, input) => {
    const added = rule(next("rule"), input.kind, input.amount, input.percent);
    rules.push(added);
    return delay({ ...added });
  },
  changeRule: (id, patch) => {
    const found = find(rules, id, "The alert");
    Object.assign(found, patch, { open_since: null, open_title: null });
    return delay({ ...found });
  },
  deleteRule: (id) => {
    remove(rules, id);
    return delay(undefined);
  },
  addChannel: (_projectId, input) => {
    const channel: AlertChannel = {
      id: next("chn"),
      kind: input.kind,
      name: input.name,
      emails: input.emails ?? [],
      host: input.url ? new URL(input.url).host : null,
      enabled: true,
      created_at: "2026-12-25T09:00:00Z",
    };
    channels.push(channel);
    return delay({
      channel: { ...channel },
      signing_key: input.kind === "webhook" ? key() : null,
    });
  },
  changeChannel: (id, patch) => {
    const found = find(channels, id, "The channel");
    if (patch.name !== undefined) found.name = patch.name;
    if (patch.emails) found.emails = patch.emails;
    if (patch.url) found.host = new URL(patch.url).host;
    if (patch.enabled !== undefined) found.enabled = patch.enabled;
    return delay({ channel: { ...found }, signing_key: patch.new_signing_key ? key() : null });
  },
  deleteChannel: (id) => {
    remove(channels, id);
    return delay(undefined);
  },
  test: (id) => {
    const found = find(channels, id, "The channel");
    const to = found.kind === "email" ? found.emails : [found.host ?? ""];
    return delay(to.map((r) => delivery(next("dlv"), found.name, r, { moment: "test" })));
  },
};
