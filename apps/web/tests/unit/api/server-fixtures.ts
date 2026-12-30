/** Server answers for the scan and workspace endpoints, shaped like lib/api/openapi.json. */
import type { Schema } from "@/lib/api/types";

const attr = (value: unknown, source: Schema<"Source"> = "code") => ({
  value,
  source,
  reason: null,
  origin: { file: "main.tf", line: 3 },
});

export function scanOut(
  id: string,
  createdAt: string,
  status: Schema<"ScanStatus"> = "done",
  number = 1,
) {
  return {
    id,
    project_id: "prj-1",
    number,
    name: null,
    display_name: `Scan #${String(number)}`,
    parent_scan_id: null,
    source: "upload" as const,
    status,
    error: null,
    tool_version: "0.0.1a1",
    schema_version: "1.0",
    stack_kind: "terraform",
    stats: { resources: 3, edges: 2 },
    created_at: createdAt,
    created_by_user_id: "usr-1",
    created_by_agent_key_id: null,
    short_id: "9ac41d7",
    message: null,
    branch: "main",
    parents: [],
    tags: [],
    live: false,
    author: null,
    deployments: [],
    base_framework: "terraform" as const,
    total_usd: null,
    unpriced: 0,
    holds_users: null,
    counts: { added: null, changed: null, removed: null, resources: 3 },
  };
}

export const GRAPH: Schema<"GraphView"> = {
  resources: [
    {
      address: "aws_instance.api[0]",
      provider: "aws",
      type: "aws_instance",
      name: "api",
      mode: "managed",
      attributes: { instance_type: attr("t3.large") },
      placement: {
        region: attr("ap-south-1"),
        zone: attr("ap-south-1a"),
        network_id: attr("aws_vpc.main"),
        subnet_id: attr("aws_subnet.a"),
      },
      conditional: false,
      derived_from: null,
      source_ref: { file: "main.tf", line: 1 },
      state: "priced",
      security_groups: ["aws_security_group.api"],
    },
    {
      address: "aws_db_instance.main",
      provider: "aws",
      type: "aws_db_instance",
      name: "main",
      mode: "managed",
      attributes: { instance_class: attr("db.t3.medium", "variable") },
      placement: { region: attr("ap-south-1"), zone: attr("ap-south-1b") },
      conditional: false,
      derived_from: null,
      source_ref: null,
      state: "priced_with_assumptions",
      security_groups: [],
    },
    {
      address: "aws_db_instance.main_standby",
      provider: "aws",
      type: "aws_db_instance",
      name: "main_standby",
      mode: "managed",
      attributes: {},
      placement: { region: attr("ap-south-1"), zone: attr("ap-south-1b") },
      conditional: false,
      derived_from: "aws_db_instance.main",
      source_ref: null,
      state: "free",
      security_groups: [],
    },
  ],
  edges: [
    {
      from: "aws_instance.api[0]",
      to: "aws_db_instance.main",
      kind: "reference",
      attribute: "host",
    },
    {
      from: "aws_instance.api[0]",
      to: "aws_db_instance.main",
      kind: "reference",
      attribute: "port",
    },
    {
      from: "aws_db_instance.main_standby",
      to: "aws_db_instance.main",
      kind: "derived",
      attribute: null,
    },
  ],
  groups: [
    {
      id: "aws",
      kind: "provider",
      label: "AWS",
      members: [],
      children: [
        {
          id: "aws/ap-south-1",
          kind: "region",
          label: "Mumbai (ap-south-1)",
          members: [],
          children: [
            {
              id: "aws/ap-south-1/aws_vpc.main",
              kind: "network",
              label: "main VPC",
              members: [],
              children: [],
            },
          ],
        },
      ],
    },
  ],
  security_group_hulls: { "aws_security_group.api": ["aws_instance.api[0]"] },
};

export const UNKNOWNS: Schema<"UnknownsView"> = {
  unknowns: [
    {
      address: null,
      attribute: null,
      reason: "var.db_class has no value",
      fillable: true,
      variable: "db_class",
      depends_on_vars: [],
      read_by: "price",
      readers: ["aws_db_instance.main"],
      secret: false,
    },
    {
      address: "aws_instance.api[0]",
      attribute: "ami",
      reason: "Read from a data source",
      fillable: false,
      variable: null,
      depends_on_vars: [],
      read_by: null,
      readers: [],
      secret: false,
    },
  ],
  fillable_count: 1,
  warnings: [
    {
      code: "unknown_type",
      message: "aws_foo is not in the catalog",
      origin: { file: "x.tf", line: 9 },
    },
  ],
};

export function scenarioOut(
  id: string,
  version: number,
  overrides: Record<string, Record<string, unknown>> = {},
): Schema<"ScenarioOut"> {
  return {
    id,
    scan_id: "scan-1",
    name: id === "scn-base" ? "Baseline" : "Bigger database",
    is_baseline: id === "scn-base",
    version,
    spec: {
      overrides,
      toggles: {},
      added_resources: [],
      attribute_fills: {},
      variable_fills: { db_class: "db.m6g.large" },
      load_inputs: { driver_values: { users: 1000 }, peak_factor: 2, scale: 1, time_profile: null },
      pricing: null,
      definition_set_version_id: null,
    },
    created_at: "2026-12-20T10:00:00Z",
    updated_at: "2026-12-20T10:00:00Z",
  };
}

export function evaluationOut(totalUsd: string, dbUsd: string): Schema<"EvaluationOut"> {
  return {
    evaluation_id: `ev-${totalUsd}`,
    input_hash: `hash-${totalUsd}`,
    cached: false,
    duration_ms: 12,
    rule_titles: { nat_processing: "Data through the NAT gateway" },
    estimate: {
      line_items: [
        {
          address: "aws_db_instance.main",
          component_id: "instance_hours",
          category: "fixed" as const,
          quantity: "730",
          unit: "hours",
          unit_price_usd: "0.1",
          monthly_usd: dbUsd,
          priced: true,
          reason: null,
          price_skus: ["SKU1"],
          alternatives: [],
          snapshot_id: "snap-1",
          input_sources: { instance_class: "variable" as const },
          rule_id: null,
          flow: null,
        },
        {
          address: "aws_instance.api[0]",
          component_id: "nat_data_processed",
          category: "hidden" as const,
          quantity: null,
          unit: "GB",
          unit_price_usd: "0.045",
          monthly_usd: null,
          priced: false,
          reason: "Usage not provided",
          price_skus: [],
          alternatives: [],
          snapshot_id: null,
          input_sources: {},
          rule_id: "nat_processing",
          flow: null,
        },
      ],
      resource_states: {
        "aws_db_instance.main": "priced_with_assumptions" as const,
        "aws_instance.api[0]": "unpriced" as const,
      },
      resource_reasons: { "aws_instance.api[0]": "Usage not provided" },
      totals: {
        total_usd: totalUsd,
        by_provider: { aws: totalUsd },
        by_category: {},
        by_service: {},
      },
      coverage: {
        counts: { priced_with_assumptions: 1, unpriced: 1 },
        unpriced_reasons: {},
        score: 0.5,
        partly_priced: 0,
        charges_without_price: 0,
        left_out: [],
      },
      range_usd: [String(Number(totalUsd) * 0.9), String(Number(totalUsd) * 1.2)],
      snapshot_ids: { aws: "snap-1" },
      display: null,
      alternatives: [],
      month: 1,
    },
    load: null,
    sweep: null,
    access: [],
    scaling: [],
    notes: ["The load engine is not connected."],
    sweep_status: "unavailable" as const,
    unpriced: [
      {
        address: "aws_instance.api[0]",
        component_id: "nat_data_processed",
        code: "usage_not_set" as const,
        message: "Needs a usage figure to be priced: bytes per month.",
        usage_keys: ["bytes_per_month"],
      },
    ],
  };
}
