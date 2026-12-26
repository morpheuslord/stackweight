/** Alerts in words: what a rule watches, and what a form needs to say. */
import type { AlertChannelKind, AlertDelivery, AlertKind, AlertRule } from "./api/alerts-source";

export interface KindWords {
  id: AlertKind;
  title: string;
  about: string;
  /** What the amount is, or null where there is none. */
  unit: "usd" | "users" | "days" | null;
  field?: string;
  hint?: string;
}

export const KINDS: KindWords[] = [
  {
    id: "cost_rise",
    title: "The price goes up",
    about: "In one step: a scan, a price pull or a change of the load.",
    unit: "usd",
    field: "By more than",
  },
  {
    id: "budget",
    title: "Over a budget",
    about: "Once when it is passed, and once when it is kept again.",
    unit: "usd",
    field: "Dollars a month",
  },
  {
    id: "users",
    title: "Too few users",
    about: "The system holds fewer than it should.",
    unit: "users",
    field: "Users it should hold",
    hint: "Leave it empty for the number in the load definition.",
  },
  {
    id: "first_limit",
    title: "Another part breaks first",
    about: "What gives way first under the load is not what it was.",
    unit: null,
  },
  {
    id: "old_prices",
    title: "Old prices",
    about: "The nightly price pull has not worked for a while.",
    unit: "days",
    field: "Older than, in days",
  },
  {
    id: "scan_failed",
    title: "A scan failed",
    about: "The newest scan could not be read or priced.",
    unit: null,
  },
];

export const kindOf = (id: AlertKind): KindWords =>
  KINDS.find((k) => k.id === id) ?? (KINDS[0] as KindWords);

const figure = (text: string) => Number(text).toLocaleString("en-US", { maximumFractionDigits: 2 });

/** "Over $1,400 a month": the limit of a rule in a few words. */
export function limitWords(rule: Pick<AlertRule, "kind" | "amount" | "percent">): string {
  const n = rule.amount === null ? "" : figure(rule.amount);
  switch (rule.kind) {
    case "cost_rise":
      return rule.percent ? `By more than ${n}% in one step` : `By more than $${n} in one step`;
    case "budget":
      return `Over $${n} a month`;
    case "users":
      return n ? `Fewer than ${n}` : "Fewer than the load definition asks for";
    case "old_prices":
      return `More than ${n} ${n === "1" ? "day" : "days"} old`;
    case "first_limit":
      return "Any change of what is full first";
    case "scan_failed":
      return "The newest scan on the main branch";
  }
}

/** What is wrong with an amount, or nothing. */
export function amountProblem(kind: AlertKind, text: string): string | undefined {
  const unit = kindOf(kind).unit;
  if (unit === null || (kind === "users" && !text.trim())) return undefined;
  const plain = text.replace(/[,\s$%]/g, "");
  if (!/^\d{1,12}(\.\d{1,2})?$/.test(plain) || Number(plain) <= 0)
    return "Enter a number above 0, for example 100.";
  return undefined;
}

export const plainAmount = (text: string): string | null => text.replace(/[,\s$%]/g, "") || null;

export const CHANNELS: Record<
  AlertChannelKind,
  { title: string; about: string; field: string; example: string }
> = {
  email: {
    title: "Mail",
    about: "To members of your organisation.",
    field: "Addresses",
    example: "mira@company.com, jonas@company.com",
  },
  slack: {
    title: "Slack",
    about: "To a channel, through an incoming webhook. Mattermost works too.",
    field: "Address of the incoming webhook",
    example: "https://hooks.slack.com/services/...",
  },
  webhook: {
    title: "Webhook",
    about: "Signed JSON to a program of your own.",
    field: "Address",
    example: "https://alerts.company.com/stackweight",
  },
};

export const addresses = (text: string): string[] =>
  text
    .split(/[\s,;]+/)
    .map((x) => x.trim())
    .filter(Boolean);

export function channelProblem(kind: AlertChannelKind, text: string): string | undefined {
  if (kind === "email") {
    const list = addresses(text);
    if (!list.length) return "Enter at least one address.";
    const bad = list.find((x) => !/^[^@\s]+@[^@\s]+$/.test(x));
    return bad ? `"${bad}" is not a mail address.` : undefined;
  }
  return /^https:\/\/[^\s/.]+\.\S+$/i.test(text.trim())
    ? undefined
    : "Enter an address that starts with https://.";
}

/** Where a message is, in a word and a tone. */
export function deliveryWords(d: AlertDelivery): {
  text: string;
  tone: "low" | "mid" | "high" | "neutral";
} {
  switch (d.status) {
    case "sent":
      return { text: "sent", tone: "low" };
    case "pending":
      return { text: "waiting", tone: d.attempts > 0 && d.error ? "mid" : "neutral" };
    case "failed":
      return { text: "not sent", tone: "high" };
    case "dropped":
      return { text: "not needed", tone: "neutral" };
  }
}
