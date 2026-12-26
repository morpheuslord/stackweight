/** MOCK FIXTURE. Session, organisations, projects and scans for mock mode. */
import type { AuthConfig, Me, Project, ScanSummary, UploadProgress } from "../api/types";
import { SCANS } from "./history/data";
import { toSummary } from "./history/engine";
import { lone } from "./lone-scan";
import { scalingProjects } from "./scaling";
import { shopProject } from "./shop";

export const mockAuthConfig: AuthConfig = {
  oidc: { enabled: true, label: "Atlas SSO" },
  password_reset: true,
  remember_days: 30,
};

/** The one reset link the mock accepts: /reset-password?token=reset-mock-token. */
export const MOCK_RESET_TOKEN = "reset-mock-token";

export const mockMe: Me = {
  id: "usr_cj",
  email: "cj@atlas.example",
  display_name: "CJ",
  is_superadmin: true,
  totp_enabled: false,
  name: "CJ",
  initials: "CJ",
  orgs: [
    { id: "org_atlas", slug: "atlas-team", name: "atlas-team", role: "owner" },
    { id: "org_lab", slug: "homelab", name: "homelab", role: "admin" },
  ],
  mfa_enrolment_required: false,
};

/** Mock credentials: any email with this password signs in; "totp@" accounts get the TOTP step. */
export const MOCK_PASSWORD = "correct horse battery staple";
export const MOCK_TOTP = "246810";

const ALL = [
  "project.read",
  "project.delete",
  "project.settings.update",
  "project.access.manage",
  "scan.create",
  "history.write",
  "scan.read",
  "scan.update",
  "scan.delete",
  "scenario.write",
  "definitions.write",
  "agentkey.manage",
  "benchmarks.import",
] as const;

/** Newest first. Uploads, edits and merges in mock mode are added at the top. */
export const mockScans: ScanSummary[] = [...SCANS].sort((a, b) => b.n - a.n).map(toSummary);

export const mockProjects: Project[] = [
  {
    id: "prj_7f3a",
    org_id: "org_atlas",
    slug: "dating-app",
    name: "dating-app",
    summary: "Terraform, AWS ap-south-1",
    my_role: "maintainer",
    my_permissions: [...ALL],
    latest_scan: mockScans.find((s) => s.number === 14) ?? null,
    baseline: {
      monthly: 897,
      range: { low: 771, high: 1184 },
      coverage: 0.94,
      unpriced: 2,
      assumed: 5,
      first_bottleneck: {
        label: "db primary",
        detail: "writes/s saturate at 480 users",
        util: 2.08,
      },
      hidden_monthly: 131,
      hidden_items: [
        {
          rule_id: "aws.cross_az_transfer",
          title: "Cross-zone transfer",
          monthly: 54,
          partial: false,
          resources: 3,
        },
        {
          rule_id: "aws.nat_data_processing",
          title: "NAT gateway processing",
          monthly: 38,
          partial: false,
          resources: 1,
        },
        {
          rule_id: "aws.cloudwatch_logs",
          title: "CloudWatch log ingestion",
          monthly: 35,
          partial: false,
          resources: 3,
        },
        {
          rule_id: "aws.public_ipv4",
          title: "Public IPv4 addresses",
          monthly: 4,
          partial: false,
          resources: 2,
        },
        {
          rule_id: "aws.ebs_snapshots",
          title: "EBS snapshots",
          monthly: null,
          partial: false,
          resources: 1,
        },
      ],
      hidden_count: 5,
    },
    last_agent_contact: { key_name: "ci-runner", at: "2026-12-19T09:00:00Z", scan_number: 14 },
    settings: {
      retain_uploads: false,
      apply_free_allowances: true,
      month_hours: 730,
      accept_agent_code: false,
      discounts: { aws: "8" },
      commitments: [
        {
          provider: "aws",
          kind: "savings_plan",
          coverage_percent: "60",
          term_years: 1,
          payment: "no_upfront",
          used_percent: "100",
        },
      ],
      default_definition_set_id: null,
      default_regions: { aws: "ap-south-1" },
      display_currency: "USD",
      estimate_month: 1,
      viewers: { india: 0.8, united_states: 0.12, europe: 0.08 },
    },
    mine: true,
  },
  {
    id: "prj_2c9e",
    org_id: "org_atlas",
    slug: "payments-edge",
    name: "payments-edge",
    summary: "Terraform, AWS eu-west-1 and us-east-1",
    my_role: "editor",
    my_permissions: [
      "project.read",
      "scan.create",
      "history.write",
      "scan.read",
      "scenario.write",
      "definitions.write",
      "benchmarks.import",
    ],
    latest_scan: lone({
      id: "scan_p9",
      number: 9,
      label: "Scan #9",
      created_by_user_id: null,
      source: "agent",
      status: "done",
      stack_kind: "terraform",
      resource_count: 118,
      monthly: 4210,
      unpriced: 6,
      coverage: 0.91,
      first_bottleneck: { label: "kafka broker", at: "3.1× load", util: 0.32 },
      created_at: "2026-12-17T08:30:00Z",
      created_by: "ci-runner",
    }),
    baseline: {
      monthly: 4210,
      range: { low: 3880, high: 5120 },
      coverage: 0.91,
      unpriced: 6,
      assumed: 14,
      first_bottleneck: {
        label: "kafka broker",
        detail: "disk throughput at 3.1× load",
        util: 0.32,
      },
      hidden_monthly: 612,
      hidden_items: [
        {
          rule_id: "aws.internet_egress",
          title: "Internet egress",
          monthly: 318,
          partial: true,
          resources: 6,
        },
        {
          rule_id: "aws.cross_az_transfer",
          title: "Cross-zone transfer",
          monthly: 201,
          partial: false,
          resources: 9,
        },
        {
          rule_id: "aws.nat_data_processing",
          title: "NAT gateway processing",
          monthly: 93,
          partial: false,
          resources: 2,
        },
      ],
      hidden_count: 3,
    },
    last_agent_contact: null,
    settings: {
      retain_uploads: false,
      apply_free_allowances: true,
      month_hours: 730,
      accept_agent_code: false,
      discounts: {},
      commitments: [],
      display_currency: "USD",
      estimate_month: 1,
    },
    mine: false,
  },
  {
    id: "prj_9b10",
    org_id: "org_atlas",
    slug: "analytics-gcp",
    name: "analytics-gcp",
    summary: "Terraform, GCP asia-south1",
    my_role: "viewer",
    my_permissions: ["project.read", "scan.read"],
    latest_scan: lone({
      id: "scan_a3",
      number: 3,
      label: "Scan #3",
      created_by_user_id: "usr_cj",
      source: "upload",
      status: "done",
      stack_kind: "terraform",
      resource_count: 27,
      monthly: 688,
      unpriced: 5,
      coverage: 0.78,
      first_bottleneck: null,
      created_at: "2026-11-28T13:10:00Z",
      created_by: "Priya N",
    }),
    baseline: {
      monthly: 688,
      range: { low: 590, high: 910 },
      coverage: 0.78,
      unpriced: 5,
      assumed: 3,
      first_bottleneck: null,
      hidden_monthly: 74,
      hidden_items: [
        {
          rule_id: "gcp.egress",
          title: "Internet egress",
          monthly: 52,
          partial: false,
          resources: 2,
        },
        {
          rule_id: "gcp.cloud_logging_ingestion",
          title: "Cloud Logging ingestion",
          monthly: 22,
          partial: false,
          resources: 4,
        },
      ],
      hidden_count: 2,
    },
    last_agent_contact: null,
    settings: {
      retain_uploads: false,
      apply_free_allowances: true,
      month_hours: 730,
      accept_agent_code: false,
      discounts: {},
      commitments: [],
      display_currency: "USD",
      estimate_month: 1,
    },
    mine: false,
  },
  shopProject,
  ...scalingProjects,
  {
    id: "prj_ops1",
    org_id: "org_atlas",
    slug: "ops-tooling",
    name: "ops-tooling",
    summary: "Ansible inventory, no scans yet",
    my_role: "maintainer",
    my_permissions: [...ALL],
    latest_scan: null,
    baseline: null,
    last_agent_contact: null,
    settings: {
      retain_uploads: false,
      apply_free_allowances: true,
      month_hours: 730,
      accept_agent_code: false,
      discounts: {},
      commitments: [],
      display_currency: "USD",
      estimate_month: 1,
    },
    mine: true,
  },
];

export const mockUpload: UploadProgress = {
  file_name: "infra-2026-12-25.zip",
  size_bytes: 14_200_000,
  uploaded_bytes: 14_200_000,
  scan_number: 23,
  started_at: "2026-12-19T10:58:00Z",
  stages: [
    { id: "uploaded", label: "Uploaded", state: "done" },
    { id: "extracted", label: "Extracted 212 files", state: "done" },
    { id: "parsing", label: "Parsing Terraform: module 3 of 5", state: "active" },
    { id: "graph", label: "Building graph", state: "waiting" },
    { id: "evaluating", label: "Evaluating", state: "waiting" },
  ],
};
