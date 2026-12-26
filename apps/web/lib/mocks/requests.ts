/** MOCK FIXTURE. The dating app's three requests, step by step, scaled with the drivers. */
import type { Estimate, RequestPath, RequestStep } from "../api/types";
import type { Action } from "./catalog";

const SECONDS_PER_MONTH = 730 * 3600;
const APIS = ["aws_instance.api[0]", "aws_instance.api[1]", "aws_instance.api[2]"];
const KIB = 1024;

interface StepSeed extends Partial<RequestStep> {
  kind: string;
  operation: string;
  targets: string[];
  time_ms: number;
}

function steps(perSecond: number, seeds: StepSeed[]): RequestStep[] {
  let at = 0;
  return seeds.map((s) => {
    const step: RequestStep = {
      label: null,
      target: s.targets.length > 1 ? "aws_instance.api[*]" : (s.targets[0] ?? ""),
      share: 1,
      times: 1,
      per_second: perSecond,
      starts_ms: at,
      send_bytes: 0,
      receive_bytes: 0,
      scan_bytes: 0,
      assumed: [],
      monthly: 0,
      ...s,
    };
    at += s.time_ms;
    return step;
  });
}

const sum = (list: RequestStep[], key: "time_ms" | "send_bytes" | "receive_bytes") =>
  list.reduce((s, x) => s + x[key], 0);

export function requestsMock(rates: Record<Action, number>, estimate: Estimate): RequestPath[] {
  const cost = (address: string, share: number) =>
    (estimate.resources[address]?.monthly ?? 0) * share;
  const all = rates.send_message + rates.upload_image;
  const share = (rate: number) => (all > 0 ? rate / all : 0);
  const apiCost = (rate: number) => APIS.reduce((s, a) => s + cost(a, share(rate)), 0);

  const build = (
    action: Action,
    list: RequestStep[],
    rest: Pick<RequestPath, "path" | "at" | "body_bytes" | "reply_bytes"> & {
      path_monthly: number;
      handler_monthly: number;
    },
  ): RequestPath => {
    const rate = rates[action];
    const monthly =
      rest.path_monthly + rest.handler_monthly + list.reduce((s, x) => s + (x.monthly ?? 0), 0);
    return {
      action,
      per_second: rate,
      inside: false,
      handler_ms: sum(list, "time_ms"),
      compute_ms: list.filter((s) => s.kind === "compute").reduce((s, x) => s + x.time_ms, 0),
      pulled_bytes: sum(list, "receive_bytes"),
      pushed_bytes: sum(list, "send_bytes"),
      steps: list,
      monthly,
      per_million: rate > 0 ? (monthly / (rate * SECONDS_PER_MONTH)) * 1e6 : null,
      unpriced: [],
      routes: [
        {
          path: rest.path,
          at: rest.at,
          share: 1,
          per_second: rate,
          rules: [{ source: "aws_lb_listener.https", label: "default action" }],
          is_copy: false,
          standby: false,
          answered: null,
          missing: null,
          monthly,
        },
      ],
      ...rest,
    };
  };

  return [
    build(
      "send_message",
      steps(rates.send_message, [
        { kind: "compute", operation: "cpu_ms", targets: APIS, time_ms: 18 },
        {
          kind: "db_write",
          operation: "db_write",
          targets: ["aws_db_instance.main"],
          label: "Store the message",
          time_ms: 12,
          times: 2,
          send_bytes: 2 * KIB,
          receive_bytes: 200,
          monthly: cost("aws_db_instance.main", 0.72),
        },
        {
          kind: "push_notification",
          operation: "push_notification",
          targets: ["ext:fcm"],
          label: "Notify the other person",
          time_ms: 90,
          send_bytes: 4 * KIB,
          receive_bytes: 300,
          assumed: ["wait"],
        },
      ]),
      {
        path: [["aws_lb.public"]],
        at: APIS,
        body_bytes: 2 * KIB,
        reply_bytes: 500,
        path_monthly: cost("aws_lb.public", share(rates.send_message)),
        handler_monthly: apiCost(rates.send_message),
      },
    ),
    build(
      "upload_image",
      steps(rates.upload_image, [
        { kind: "compute", operation: "cpu_ms", targets: APIS, label: "Resize", time_ms: 40 },
        {
          kind: "object_put",
          operation: "object_put",
          targets: ["aws_s3_bucket.media"],
          time_ms: 35,
          send_bytes: 500 * KIB,
          receive_bytes: 0,
          monthly: cost("aws_s3_bucket.media", 0.8),
        },
        {
          kind: "db_write",
          operation: "db_write",
          targets: ["aws_db_instance.main"],
          time_ms: 6,
          send_bytes: 600,
          receive_bytes: 200,
          monthly: cost("aws_db_instance.main", 0.28),
        },
      ]),
      {
        path: [["aws_lb.public"]],
        at: APIS,
        body_bytes: 500 * KIB,
        reply_bytes: 400,
        path_monthly: cost("aws_lb.public", share(rates.upload_image)),
        handler_monthly: apiCost(rates.upload_image),
      },
    ),
  ];
}
