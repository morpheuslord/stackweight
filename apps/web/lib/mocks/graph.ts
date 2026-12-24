/**
 * MOCK FIXTURE. A dating-app stack on AWS ap-south-1, shaped like GET /scans/{id}/graph.
 * Used only when NEXT_PUBLIC_STACKWEIGHT_MOCK=1, until the web app talks to the server.
 */
import type {
  AttrValue,
  GraphEdge,
  GraphResource,
  GraphView,
  JSONValue,
  Source,
} from "../api/types";

import { mockAccess } from "./access-map";

export const MOCK_SCAN_ID = "scan_14";
const REGION = "ap-south-1";
const VPC = "vpc-0a1f";
const AZ_A = "ap-south-1a";
const AZ_B = "ap-south-1b";

function v(
  value: JSONValue,
  source: Source = "code",
  reason: string | null = null,
  line?: number,
): AttrValue {
  return { value, source, reason, origin: line ? { file: "app/main.tf", line } : null };
}
const none = (): AttrValue => v(null, "unknown", "not placed");

interface Spec {
  address: string;
  type: string;
  label: string;
  region?: string | null;
  zone?: string | null;
  subnet?: string | null;
  network?: string | null;
  attrs?: Record<string, AttrValue>;
  free?: boolean;
  sgs?: string[];
  derived?: { parent: string; rule_id: string };
}

function res(s: Spec): GraphResource {
  const name = s.address.split(".").at(-1)?.replace(/\[.*$/, "") ?? s.address;
  return {
    address: s.address,
    provider: "aws",
    type: s.type,
    name,
    mode: "managed",
    label: s.label,
    attributes: s.attrs ?? {},
    placement: {
      region: s.region === null ? none() : v(s.region ?? REGION, "default"),
      zone: s.zone ? v(s.zone, "code") : none(),
      network_id: s.network ? v(s.network, "code") : none(),
      subnet_id: s.subnet ? v(s.subnet, "code") : none(),
    },
    conditional: false,
    source_ref: { file: "app/main.tf", line: 1 },
    derived: s.derived ?? null,
    free: s.free ?? false,
    security_groups: s.sgs ?? [],
  };
}

const apiAttrs = (az: string, subnet: string): Record<string, AttrValue> => ({
  instance_type: v("t3.large", "variable", null, 14),
  ami: v(
    "ami-from-data.aws_ami.ubuntu",
    "assumed",
    "live lookup at plan time; Ubuntu 24.04 assumed",
    15,
  ),
  root_block_device_size: v(8, "assumed", "root volume 8 GB gp3 from the AMI default", 16),
  monitoring: v(false, "default"),
  availability_zone: v(az, "code"),
  subnet_id: v(subnet, "code"),
});

const resources: GraphResource[] = [
  res({
    address: "aws_cloudfront_distribution.media",
    type: "aws_cloudfront_distribution",
    label: "cdn",
    region: null,
    attrs: {
      price_class: v("PriceClass_200", "code", null, 88),
      http_version: v("http2and3", "default"),
    },
  }),
  res({
    address: "aws_wafv2_web_acl.edge",
    type: "aws_wafv2_web_acl",
    label: "waf",
    region: null,
    attrs: { scope: v("CLOUDFRONT", "code", null, 102) },
  }),
  res({
    address: "aws_s3_bucket.media",
    type: "aws_s3_bucket",
    label: "media s3",
    attrs: {
      bucket: v("atlas-dating-media", "variable", null, 70),
      storage_class: v("STANDARD", "default"),
      versioning: v(false, "default"),
      bytes_stored_gb: v(5400, "usage", null),
    },
  }),
  res({
    address: "aws_cloudwatch_log_group.app",
    type: "aws_cloudwatch_log_group",
    label: "logs",
    attrs: { retention_in_days: v(null, "unknown", "var.log_retention_days has no value", 120) },
  }),
  res({
    address: "aws_lb.public",
    type: "aws_lb",
    label: "alb",
    network: VPC,
    sgs: ["aws_security_group.alb"],
    attrs: {
      load_balancer_type: v("application", "code", null, 40),
      internal: v(false, "code", null, 41),
      subnets: v(["subnet-pub-a", "subnet-pub-b"], "code", null, 42),
      idle_timeout: v(60, "default"),
    },
  }),
  res({
    address: "aws_instance.api[0]",
    type: "aws_instance",
    label: "api-1",
    network: VPC,
    zone: AZ_A,
    subnet: "subnet-prv-a",
    sgs: ["aws_security_group.api"],
    attrs: apiAttrs(AZ_A, "subnet-prv-a"),
  }),
  res({
    address: "aws_instance.api[1]",
    type: "aws_instance",
    label: "api-2",
    network: VPC,
    zone: AZ_A,
    subnet: "subnet-prv-a",
    sgs: ["aws_security_group.api"],
    attrs: apiAttrs(AZ_A, "subnet-prv-a"),
  }),
  res({
    address: "aws_instance.api[2]",
    type: "aws_instance",
    label: "api-3",
    network: VPC,
    zone: AZ_B,
    subnet: "subnet-prv-b",
    sgs: ["aws_security_group.api"],
    attrs: apiAttrs(AZ_B, "subnet-prv-b"),
  }),
  res({
    address: "aws_db_instance.main",
    type: "aws_db_instance",
    label: "db primary",
    network: VPC,
    zone: AZ_A,
    subnet: "subnet-prv-a",
    sgs: ["aws_security_group.db"],
    attrs: {
      instance_class: v("db.t3.medium", "code", null, 60),
      engine: v("postgres 16.4", "code", null, 61),
      allocated_storage: v(100, "variable", null, 62),
      storage_type: v("gp3", "default"),
      multi_az: v(true, "code", null, 64),
      backup_retention_period: v(7, "assumed", "provider default when unset"),
      availability_zone: v(AZ_A, "code", null, 66),
    },
  }),
  res({
    address: "aws_db_instance.main#standby",
    type: "aws_db_instance",
    label: "db standby",
    network: VPC,
    zone: AZ_B,
    subnet: "subnet-prv-b",
    sgs: ["aws_security_group.db"],
    derived: { parent: "aws_db_instance.main", rule_id: "aws.rds.multi_az_standby" },
    attrs: {
      instance_class: v("db.t3.medium", "hidden", "mirrors the primary"),
      role: v("synchronous standby", "hidden", "multi_az = true"),
    },
  }),
  res({
    address: "aws_nat_gateway.main",
    type: "aws_nat_gateway",
    label: "nat-a",
    network: VPC,
    zone: AZ_A,
    subnet: "subnet-pub-a",
    attrs: {
      connectivity_type: v("public", "default"),
      subnet_id: v("subnet-pub-a", "code", null, 30),
    },
  }),
  res({
    address: "aws_eip.nat",
    type: "aws_eip",
    label: "nat ip",
    network: VPC,
    zone: AZ_A,
    subnet: "subnet-pub-a",
    attrs: { domain: v("vpc", "code", null, 28) },
  }),
  res({
    address: "aws_cloudwatch_metric_alarm.db_cpu",
    type: "aws_cloudwatch_metric_alarm",
    label: "alarm db cpu",
    attrs: { threshold: v(80, "code", null, 130) },
  }),
  res({
    address: "aws_cloudwatch_metric_alarm.api_cpu",
    type: "aws_cloudwatch_metric_alarm",
    label: "alarm api cpu",
    attrs: { threshold: v(75, "code", null, 136) },
  }),
];

const free: Spec[] = [
  { address: "aws_vpc.main", type: "aws_vpc", label: "vpc", network: VPC },
  {
    address: "aws_internet_gateway.main",
    type: "aws_internet_gateway",
    label: "igw",
    network: VPC,
  },
  {
    address: "aws_subnet.public[0]",
    type: "aws_subnet",
    label: "public a",
    network: VPC,
    zone: AZ_A,
  },
  {
    address: "aws_subnet.private[0]",
    type: "aws_subnet",
    label: "private a",
    network: VPC,
    zone: AZ_A,
  },
  {
    address: "aws_subnet.public[1]",
    type: "aws_subnet",
    label: "public b",
    network: VPC,
    zone: AZ_B,
  },
  {
    address: "aws_subnet.private[1]",
    type: "aws_subnet",
    label: "private b",
    network: VPC,
    zone: AZ_B,
  },
  { address: "aws_route_table.public", type: "aws_route_table", label: "rt public", network: VPC },
  {
    address: "aws_route_table.private",
    type: "aws_route_table",
    label: "rt private",
    network: VPC,
  },
  { address: "aws_security_group.alb", type: "aws_security_group", label: "sg-alb", network: VPC },
  { address: "aws_security_group.api", type: "aws_security_group", label: "sg-api", network: VPC },
  { address: "aws_security_group.db", type: "aws_security_group", label: "sg-db", network: VPC },
  {
    address: "aws_lb_target_group.api",
    type: "aws_lb_target_group",
    label: "tg api",
    network: VPC,
  },
  { address: "aws_lb_listener.https", type: "aws_lb_listener", label: "listener", network: VPC },
  {
    address: "aws_db_subnet_group.main",
    type: "aws_db_subnet_group",
    label: "db subnets",
    network: VPC,
  },
  { address: "aws_iam_role.api", type: "aws_iam_role", label: "role api" },
  {
    address: "aws_iam_instance_profile.api",
    type: "aws_iam_instance_profile",
    label: "profile api",
  },
  { address: "aws_acm_certificate.edge", type: "aws_acm_certificate", label: "cert", region: null },
  {
    address: "aws_s3_bucket_public_access_block.media",
    type: "aws_s3_bucket_public_access_block",
    label: "s3 block",
  },
  {
    address: "aws_s3_bucket_lifecycle_configuration.media",
    type: "aws_s3_bucket_lifecycle_configuration",
    label: "s3 lifecycle",
  },
];
for (const f of free) resources.push(res({ ...f, free: true }));

function edge(from: string, to: string, opts: Partial<GraphEdge> = {}): GraphEdge {
  return {
    id: `${from}->${to}`,
    from,
    to,
    kind: "data_flow",
    attribute: null,
    billable: null,
    crosses_zone: false,
    ...opts,
  };
}

const APIS = ["aws_instance.api[0]", "aws_instance.api[1]", "aws_instance.api[2]"];
const edges: GraphEdge[] = [
  edge("ext:users", "aws_cloudfront_distribution.media"),
  edge("ext:users", "aws_lb.public"),
  edge("aws_cloudfront_distribution.media", "aws_s3_bucket.media", { billable: "egress" }),
  ...APIS.map((a) => edge("aws_lb.public", a)),
  ...APIS.map((a) =>
    edge(a, "aws_db_instance.main", {
      crosses_zone: a.endsWith("[2]"),
      billable: a.endsWith("[2]") ? "cross_zone" : null,
    }),
  ),
  ...APIS.map((a) =>
    edge(a, "aws_nat_gateway.main", {
      crosses_zone: a.endsWith("[2]"),
      billable: a.endsWith("[2]") ? "cross_zone" : "nat",
    }),
  ),
  edge("aws_instance.api[0]", "aws_s3_bucket.media"),
  ...APIS.map((a) => edge(a, "aws_cloudwatch_log_group.app")),
  edge("aws_db_instance.main", "aws_db_instance.main#standby", {
    crosses_zone: true,
    billable: "cross_zone",
  }),
  edge("aws_nat_gateway.main", "ext:fcm", { billable: "nat" }),
  edge("aws_cloudfront_distribution.media", "aws_wafv2_web_acl.edge", {
    kind: "reference",
    attribute: "web_acl_id",
  }),
];

export const mockGraph: GraphView = {
  scan_id: MOCK_SCAN_ID,
  resources,
  edges,
  security_groups: [
    { address: "aws_security_group.alb", label: "sg-alb", members: ["aws_lb.public"] },
    { address: "aws_security_group.api", label: "sg-api", members: APIS },
    {
      address: "aws_security_group.db",
      label: "sg-db",
      members: ["aws_db_instance.main", "aws_db_instance.main#standby"],
    },
  ],
  externals: [
    { id: "ext:users", label: "users", kind: "actor" },
    { id: "ext:fcm", label: "push (fcm)", kind: "service" },
  ],
  labels: {
    aws: "AWS",
    [REGION]: "ap-south-1, Mumbai",
    [VPC]: "vpc main",
    [AZ_A]: "az a",
    [AZ_B]: "az b",
    "subnet-pub-a": "public a",
    "subnet-prv-a": "private a",
    "subnet-pub-b": "public b",
    "subnet-prv-b": "private b",
  },
  access: mockAccess,
};
