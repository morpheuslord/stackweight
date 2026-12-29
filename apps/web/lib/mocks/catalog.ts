/**
 * MOCK FIXTURE. Capacities, prices and per-event amounts for the dating-app stack, so the
 * mock evaluator can respond to driver and attribute edits. None of these numbers are used
 * outside mock mode; the real values come from the server's catalog and price snapshots.
 */
import type { Benchmark, LineItem, Source } from "../api/types";

export type Action = "send_message" | "upload_image" | "view_image";
export const ACTIONS: Action[] = ["send_message", "upload_image", "view_image"];
export const ACTION_DRIVER: Record<Action, string> = {
  send_message: "messages_per_user",
  upload_image: "images_per_user",
  view_image: "images_per_user",
};

export type PerEvent = Partial<Record<Action, number>>;

export interface DimSpec {
  dimension: string;
  unit: string;
  per_event: PerEvent;
  split: number;
  /** Capacity key looked up by the resource's class attribute, or a fixed value. */
  capacity: { byClass: string } | { fixed: number | null; reason?: string; benchmark?: Benchmark };
  expression: string;
}

const bench = (id: string, label: string): Benchmark => ({ id, label, url: null });

export const CLASS_CAPACITY: Record<
  string,
  Record<string, { capacity: number; benchmark: Benchmark }>
> = {
  "t3.large": {
    "requests/s": {
      capacity: 1400,
      benchmark: bench("wrk.node.t3.large", "wrk, node api, t3.large"),
    },
  },
  "t3.xlarge": {
    "requests/s": {
      capacity: 2700,
      benchmark: bench("wrk.node.t3.xlarge", "wrk, node api, t3.xlarge"),
    },
  },
  "db.t3.medium": {
    "writes/s": {
      capacity: 2400,
      benchmark: bench("pgbench.db.t3.medium", "pgbench, db.t3.medium"),
    },
    connections: {
      capacity: 405,
      benchmark: bench("rds.max_connections.4gib", "RDS max_connections, 4 GiB"),
    },
  },
  "db.r6g.large": {
    "writes/s": {
      capacity: 8200,
      benchmark: bench("pgbench.db.r6g.large", "pgbench, db.r6g.large"),
    },
    connections: {
      capacity: 1600,
      benchmark: bench("rds.max_connections.16gib", "RDS max_connections, 16 GiB"),
    },
  },
  "db.m6g.large": {
    "writes/s": {
      capacity: 4800,
      benchmark: bench("pgbench.db.m6g.large", "pgbench, db.m6g.large"),
    },
    connections: {
      capacity: 820,
      benchmark: bench("rds.max_connections.8gib", "RDS max_connections, 8 GiB"),
    },
  },
};

export const CLASS_PRICE: Record<string, number> = {
  "t3.large": 60.74,
  "t3.xlarge": 121.47,
  "db.t3.medium": 98.0,
  "db.r6g.large": 216.08,
  "db.t3.large": 196.0,
  "db.m6g.large": 227.76,
};

/**
 * Class names a price list would hold for each type, beside the benchmarked ones, so mock
 * suggestions show classes whose capacity (and, for db.t3.xlarge, price) is unknown.
 */
export const LISTED_CLASSES: Record<string, string[]> = {
  aws_db_instance: ["db.t3.micro", "db.t3.medium", "db.t3.large", "db.t3.xlarge"],
  aws_instance: ["t3.medium", "t3.large", "t3.xlarge", "t3.2xlarge"],
};

export const CLASS_ATTRIBUTE: Record<string, string> = {
  aws_instance: "instance_type",
  aws_db_instance: "instance_class",
};

const API_DIMS: DimSpec[] = [
  {
    dimension: "requests/s",
    unit: "req/s",
    per_event: { send_message: 1, upload_image: 1 },
    split: 3,
    capacity: { byClass: "requests/s" },
    expression: "(send_message + upload_image) ÷ 3 instances",
  },
];
const DB_DIMS: DimSpec[] = [
  {
    dimension: "writes/s",
    unit: "writes/s",
    per_event: { send_message: 2, upload_image: 1 },
    split: 1,
    capacity: { byClass: "writes/s" },
    expression: "send_message × 2 + upload_image × 1",
  },
  {
    dimension: "connections",
    unit: "conns",
    per_event: { send_message: 0.12, upload_image: 0.06 },
    split: 1,
    capacity: { byClass: "connections" },
    expression: "rate × latency (120 ms, 60 ms)",
  },
  {
    dimension: "cpu ms/s",
    unit: "ms/s",
    per_event: { send_message: 0.4, upload_image: 0.9 },
    split: 1,
    capacity: { fixed: null, reason: "No CPU benchmark for this engine and class yet" },
    expression: "rate × cpu_ms",
  },
];

export const LOAD_SPECS: Record<string, DimSpec[]> = {
  "aws_instance.api[0]": API_DIMS,
  "aws_instance.api[1]": API_DIMS,
  "aws_instance.api[2]": API_DIMS,
  "aws_db_instance.main": DB_DIMS,
  "aws_db_instance.main#standby": DB_DIMS.slice(0, 1).map((d) => ({
    ...d,
    expression: "replicated from the primary",
  })),
  "aws_lb.public": [
    {
      dimension: "requests/s",
      unit: "req/s",
      per_event: { send_message: 1, upload_image: 1 },
      split: 1,
      capacity: { fixed: null, reason: "Scales with load; billed per LCU, no fixed capacity" },
      expression: "send_message + upload_image",
    },
  ],
  "aws_nat_gateway.main": [
    {
      dimension: "throughput",
      unit: "KB/s",
      per_event: { send_message: 4 },
      split: 1,
      capacity: {
        fixed: 400000,
        benchmark: bench("aws.nat.bandwidth", "AWS NAT gateway bandwidth, 5 Gbps sustained"),
      },
      expression: "push_notification × 4 KiB",
    },
  ],
  "aws_s3_bucket.media": [
    {
      dimension: "puts/s",
      unit: "puts/s",
      per_event: { upload_image: 1 },
      split: 1,
      capacity: {
        fixed: 3500,
        benchmark: bench("aws.s3.prefix.put", "S3 PUT per prefix, AWS docs"),
      },
      expression: "upload_image × 1",
    },
    {
      dimension: "gets/s",
      unit: "gets/s",
      per_event: { view_image: 0.05 },
      split: 1,
      capacity: {
        fixed: 5500,
        benchmark: bench("aws.s3.prefix.get", "S3 GET per prefix, AWS docs"),
      },
      expression: "view_image × 5% miss",
    },
  ],
  "aws_cloudfront_distribution.media": [
    {
      dimension: "requests/s",
      unit: "req/s",
      per_event: { view_image: 1 },
      split: 1,
      capacity: { fixed: null, reason: "Managed edge; no per-distribution capacity" },
      expression: "view_image",
    },
  ],
  "aws_cloudwatch_log_group.app": [
    {
      dimension: "ingest",
      unit: "KB/s",
      per_event: { send_message: 0.04, upload_image: 0.04 },
      split: 1,
      capacity: { fixed: null, reason: "Ingestion quota is per account, not modelled" },
      expression: "40 B per request",
    },
  ],
};

export interface EdgeSpec {
  operation: string;
  per_event: PerEvent;
  split: number;
  unit: string;
  cost: number | null;
}
const e = (
  operation: string,
  per_event: PerEvent,
  split = 1,
  unit = "/s",
  cost: number | null = null,
): EdgeSpec => ({
  operation,
  per_event,
  split,
  unit,
  cost,
});

export const EDGE_SPECS: Record<string, EdgeSpec> = {
  "ext:users->aws_cloudfront_distribution.media": e("image views", { view_image: 1 }),
  "ext:users->aws_lb.public": e("requests", { send_message: 1, upload_image: 1 }),
  "aws_cloudfront_distribution.media->aws_s3_bucket.media": e("cache misses", { view_image: 0.05 }),
  "aws_lb.public->aws_instance.api[0]": e("requests", { send_message: 1, upload_image: 1 }, 3),
  "aws_lb.public->aws_instance.api[1]": e("requests", { send_message: 1, upload_image: 1 }, 3),
  "aws_lb.public->aws_instance.api[2]": e("requests", { send_message: 1, upload_image: 1 }, 3),
  "aws_instance.api[0]->aws_db_instance.main": e("writes", { send_message: 2, upload_image: 1 }, 3),
  "aws_instance.api[1]->aws_db_instance.main": e("writes", { send_message: 2, upload_image: 1 }, 3),
  "aws_instance.api[2]->aws_db_instance.main": e(
    "writes",
    { send_message: 2, upload_image: 1 },
    3,
    "/s",
    4,
  ),
  "aws_instance.api[0]->aws_nat_gateway.main": e("push", { send_message: 1 }, 3),
  "aws_instance.api[1]->aws_nat_gateway.main": e("push", { send_message: 1 }, 3),
  "aws_instance.api[2]->aws_nat_gateway.main": e("push", { send_message: 1 }, 3, "/s", 8),
  "aws_instance.api[0]->aws_s3_bucket.media": e("uploads", { upload_image: 1 }),
  "aws_instance.api[0]->aws_cloudwatch_log_group.app": e(
    "log KB",
    { send_message: 0.04, upload_image: 0.04 },
    3,
  ),
  "aws_instance.api[1]->aws_cloudwatch_log_group.app": e(
    "log KB",
    { send_message: 0.04, upload_image: 0.04 },
    3,
  ),
  "aws_instance.api[2]->aws_cloudwatch_log_group.app": e(
    "log KB",
    { send_message: 0.04, upload_image: 0.04 },
    3,
  ),
  "aws_db_instance.main->aws_db_instance.main#standby": e(
    "replication",
    { send_message: 2, upload_image: 1 },
    1,
    "/s",
    6,
  ),
  "aws_nat_gateway.main->ext:fcm": e("push", { send_message: 1 }, 1, "/s", 62),
};

export interface CostSpec {
  component_id: string;
  description: string;
  category: LineItem["category"];
  /** Fixed monthly, or the monthly at base load for usage lines. Null when unpriced. */
  base: number | null;
  usage: PerEvent | null;
  priceByClass?: boolean;
  sources: Record<string, Source>;
  rule_id?: string;
  reason?: string;
  /** Variable or attribute fill that prices an unpriced line. */
  fill?: { variable?: string; perUnit: number };
  /** The usage figure it rests on: worked out from the stack, or one nobody gave (no value). */
  figure?: {
    key: string;
    value: number | null;
    perUnit: number;
    reason: string;
    reference: string;
  };
}

const c = (
  s: Partial<CostSpec> & Pick<CostSpec, "component_id" | "description" | "base">,
): CostSpec => ({
  category: "fixed",
  usage: null,
  sources: { quantity: "code" },
  ...s,
});
const API_COST: CostSpec[] = [
  c({
    component_id: "compute",
    description: "Instance hours, 730 h",
    base: null,
    priceByClass: true,
    sources: { instance_type: "variable" },
  }),
  c({
    component_id: "root_volume",
    description: "Root volume 8 GB gp3",
    base: 0.64,
    sources: { size: "assumed" },
  }),
];

export const COST_SPECS: Record<string, CostSpec[]> = {
  "aws_instance.api[0]": API_COST,
  "aws_instance.api[1]": API_COST,
  "aws_instance.api[2]": [
    ...API_COST,
    c({
      component_id: "cross_zone",
      description: "Cross-zone transfer to db and nat-a",
      base: 12,
      category: "hidden",
      usage: { send_message: 2, upload_image: 1 },
      rule_id: "aws.cross_zone_transfer",
      sources: { bytes: "usage" },
    }),
  ],
  "aws_db_instance.main": [
    c({
      component_id: "compute",
      description: "Instance hours, Multi-AZ, 730 h",
      base: null,
      priceByClass: true,
      sources: { instance_class: "code", multi_az: "code" },
    }),
    c({
      component_id: "storage",
      description: "Storage 100 GB gp3, Multi-AZ",
      base: 23,
      sources: { allocated_storage: "variable" },
    }),
    c({
      component_id: "replication",
      description: "Replication to az b",
      base: 6,
      category: "hidden",
      usage: { send_message: 2, upload_image: 1 },
      rule_id: "aws.rds.multi_az_transfer",
      sources: { bytes: "usage" },
    }),
    c({
      component_id: "backup",
      description: "Backup storage over free tier",
      base: null,
      category: "usage",
      reason: "usage_not_provided",
      figure: {
        key: "backup_stored_bytes",
        value: null,
        perUnit: 0.095e-9,
        reason: "",
        reference: "https://aws.amazon.com/rds/postgresql/pricing/",
      },
      sources: { bytes: "unknown" },
    }),
  ],
  "aws_lb.public": [
    c({ component_id: "hours", description: "Load balancer hours, 730 h", base: 16.43 }),
    c({
      component_id: "lcu",
      description: "Capacity units",
      base: 29.57,
      category: "usage",
      usage: { send_message: 1, upload_image: 1 },
      sources: { lcu: "usage" },
    }),
    c({
      component_id: "ipv4",
      description: "Public IPv4, 2 nodes",
      base: 7.3,
      category: "hidden",
      rule_id: "aws.public_ipv4",
    }),
  ],
  "aws_nat_gateway.main": [
    c({ component_id: "hours", description: "NAT gateway hours, 730 h", base: 32.85 }),
    c({
      component_id: "processing",
      description: "Data processing, push to FCM",
      base: 62,
      category: "hidden",
      usage: { send_message: 1 },
      rule_id: "aws.nat_processing",
      sources: { bytes: "usage" },
    }),
  ],
  "aws_eip.nat": [
    c({
      component_id: "ipv4",
      description: "Public IPv4 address",
      base: 3.65,
      category: "hidden",
      rule_id: "aws.public_ipv4",
    }),
  ],
  "aws_s3_bucket.media": [
    c({
      component_id: "storage",
      description: "Standard storage",
      base: 52.4,
      category: "usage",
      usage: { upload_image: 1 },
      sources: { bytes_stored: "usage" },
    }),
    c({
      component_id: "requests",
      description: "PUT and GET requests",
      base: 4.6,
      category: "usage",
      usage: { upload_image: 1, view_image: 0.05 },
      sources: { requests: "usage" },
      figure: {
        key: "requests_per_month",
        value: 920_000,
        perUnit: 5e-6,
        reason: "The requests of the load; crawlers and retries come on top",
        reference: "https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingMetadata.html",
      },
    }),
  ],
  "aws_cloudfront_distribution.media": [
    c({
      component_id: "egress",
      description: "Data transfer out, India edge",
      base: 316.25,
      category: "usage",
      usage: { view_image: 1 },
      sources: { bytes_out: "usage" },
    }),
    c({
      component_id: "requests",
      description: "HTTPS requests",
      base: 8.61,
      category: "usage",
      usage: { view_image: 1 },
      sources: { requests: "usage" },
      figure: {
        key: "requests_per_month",
        value: 8_610_000,
        perUnit: 1e-6,
        reason: "The requests of the load; crawlers and retries come on top",
        reference: "https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingMetadata.html",
      },
    }),
  ],
  "aws_cloudwatch_metric_alarm.db_cpu": [
    c({ component_id: "alarm", description: "Standard alarm", base: 0.1 }),
  ],
  "aws_cloudwatch_metric_alarm.api_cpu": [
    c({ component_id: "alarm", description: "Standard alarm", base: 0.1 }),
  ],
  "aws_cloudwatch_log_group.app": [
    c({
      component_id: "ingestion",
      description: "Log ingestion",
      // 40 after the free 5 GB the mock evaluator takes off as its own line.
      base: 42.5,
      category: "hidden",
      usage: { send_message: 1, upload_image: 1 },
      rule_id: "aws.logs_ingestion",
      sources: { log_bytes: "usage" },
      figure: {
        key: "log_bytes_ingested_per_month",
        value: 85e9,
        perUnit: 0.5e-9,
        reason: "Assumed: 2 KB of logs for each request that the load brings",
        reference: "https://aws.amazon.com/cloudwatch/pricing/",
      },
    }),
    c({
      component_id: "storage",
      description: "Log storage",
      base: null,
      category: "usage",
      reason: "variable_without_value",
      fill: { variable: "log_retention_days", perUnit: 0.155 },
      sources: { retention_in_days: "unknown" },
    }),
  ],
  "aws_wafv2_web_acl.edge": [
    c({
      component_id: "acl",
      description: "Web ACL",
      base: null,
      reason: "no_cost_model",
      sources: {},
    }),
  ],
};

/** Resources priced with an assumption in the baseline. */
export const ASSUMED = new Set([
  "aws_instance.api[0]",
  "aws_instance.api[1]",
  "aws_instance.api[2]",
  "aws_db_instance.main",
  "aws_s3_bucket.media",
]);

export const BASE_DRIVERS = { users: 1000, messages_per_user: 1, images_per_user: 1 };
export const BASE_RATES: Record<Action, number> = {
  send_message: 1000,
  upload_image: 500,
  view_image: 500,
};
