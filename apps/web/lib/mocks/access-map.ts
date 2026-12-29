/** MOCK FIXTURE. The access map of the dating-app stack, shaped like GET /scans/{id}/access. */
import type { AccessMap, PathCheck, Reach } from "../api/types";

const APIS = ["aws_instance.api[0]", "aws_instance.api[1]", "aws_instance.api[2]"];
const group = (name: string, ports: string, via: string) => ({
  kind: "group" as const,
  name,
  ports,
  via,
});
const anyone = (ports: string, via: string) => ({
  kind: "internet" as const,
  name: null,
  ports,
  via,
});

const inside = (address: string, origin: Reach["origins"][number]): Reach => ({
  address,
  level: "network",
  public_address: false,
  origins: [origin],
  front: [],
});

export const mockAccess: AccessMap = {
  reach: [
    {
      address: "aws_cloudfront_distribution.media",
      level: "internet",
      public_address: true,
      origins: [anyone("443", "aws_cloudfront_distribution.media")],
      front: [],
    },
    ...APIS.map((a) =>
      inside(a, group("aws_security_group.alb", "8080", "aws_security_group.api")),
    ),
    inside(
      "aws_db_instance.main",
      group("aws_security_group.api", "5432", "aws_security_group.db"),
    ),
    {
      address: "aws_lb.public",
      level: "internet",
      public_address: true,
      origins: [anyone("443", "aws_security_group.alb"), anyone("80", "aws_security_group.alb")],
      front: [],
    },
    {
      address: "aws_s3_bucket.media",
      level: "cloudfront",
      public_address: true,
      origins: [
        {
          kind: "cloudfront",
          name: "CloudFront's origin access",
          ports: "all",
          via: "aws_s3_bucket_policy.media",
        },
      ],
      front: ["aws_cloudfront_distribution.media"],
    },
  ],
  private: [
    {
      service: "twingate",
      address: "twingate_resource.database",
      who: ["Developers"],
      reaches: null,
      ports: "tcp 5432",
      targets: ["aws_db_instance.main"],
      runs_on: [],
      note: null,
    },
  ],
  permissions: APIS.flatMap((holder) => [
    {
      holder,
      role: "aws_iam_role.api",
      effect: "allow" as const,
      actions: ["s3:PutObject", "s3:GetObject"],
      targets: ["aws_s3_bucket.media"],
      resource: null,
      known: true,
      policy: "aws_iam_role_policy.api",
    },
    {
      holder,
      role: "aws_iam_role.api",
      effect: "allow" as const,
      actions: ["logs:PutLogEvents"],
      targets: ["aws_cloudwatch_log_group.app"],
      resource: null,
      known: true,
      policy: "aws_iam_role_policy.api",
    },
  ]),
  findings: [
    {
      code: "origin_open",
      severity: "info",
      address: "aws_lb.public",
      message: "aws_lb.public also accepts plain HTTP on port 80 from any address.",
      related: ["aws_security_group.alb"],
    },
  ],
};

export const MOCK_ACCESS_CHECKS: PathCheck[] = [
  ...APIS.map((target) => ({
    source: "aws_lb.public",
    target,
    network: "yes" as const,
    permission: null,
    reason: null,
  })),
  ...APIS.map((source) => ({
    source,
    target: "aws_db_instance.main",
    network: "yes" as const,
    permission: null,
    reason: null,
  })),
  {
    source: "aws_instance.api[0]",
    target: "aws_s3_bucket.media",
    network: null,
    permission: "yes",
    reason: null,
  },
];
