/**
 * MOCK FIXTURE. An online shop on seven platforms: AWS behind Cloudflare, a front end on
 * Vercel, three hosted databases, a payment API and a data lake. `shop.json` holds what the
 * real engine answers for it (`python tools/web/mock_shop.py`), and loads on first use.
 */
import { lone } from "./lone-scan";
import { toEvaluation, toGraph } from "../api/adapters";
import type { Schema } from "../api/paths";
import type { DefinitionSet, Evaluation, GraphView, Project, Scenario } from "../api/types";

export const SHOP_PROJECT_ID = "prj_shop";
export const SHOP_SCAN_ID = "scan_s4";
const DURATION_MS = 180;

const load = async () => (await import("./shop.json")).default;

export async function shopGraph(): Promise<GraphView> {
  const data = await load();
  return toGraph(
    SHOP_SCAN_ID,
    data.graph as unknown as Schema<"GraphView">,
    data.access as unknown as Schema<"AccessMap">,
  );
}

/** The baseline's results: this example is always shown as the engine evaluated it. */
export async function shopEvaluation(scenarioId: string): Promise<Evaluation> {
  const data = await load();
  const out = {
    ...data.evaluation,
    evaluation_id: "ev_shop",
    input_hash: "shop",
    duration_ms: DURATION_MS,
    sweep_status: "ready",
  };
  return toEvaluation(out as unknown as Schema<"EvaluationOut">, scenarioId, 2);
}

export async function shopDefinitions(): Promise<DefinitionSet> {
  const data = await load();
  return {
    id: "ds_shop",
    name: "Shop",
    description: "What people do in the shop, step by step, and the services each step uses.",
    versions: [
      { id: "dsv_shop", version: 1, created_at: "2026-12-23T09:00:00Z", created_by: "CJ" },
    ],
    source_yaml: data.definitions,
  };
}

export const shopScenarios: Scenario[] = [
  {
    id: "scn_shop",
    scan_id: SHOP_SCAN_ID,
    name: "Baseline",
    is_baseline: true,
    version: "1",
    overrides: {},
    toggles: {},
    added_resources: [],
    unknown_fills: { attributes: {}, variables: {} },
    pricing_adjustments: null,
    load_inputs: {
      drivers: { users: 20000, views: 20, orders: 0.1, reports: 2 },
      peak_factor: 2,
      definition_set_version_id: "dsv_shop",
      scale: 1,
      time_profile: null,
    },
  },
];

export const shopProject: Project = {
  id: SHOP_PROJECT_ID,
  org_id: "org_atlas",
  slug: "storefront",
  name: "storefront",
  summary: "Terraform, AWS behind Cloudflare, with Vercel and hosted databases",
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
    id: SHOP_SCAN_ID,
    number: 4,
    label: "Scan #4",
    created_by_user_id: null,
    source: "agent",
    status: "done",
    stack_kind: "terraform",
    resource_count: 40,
    monthly: 1543,
    unpriced: 1,
    coverage: 0.98,
    first_bottleneck: null,
    created_at: "2026-12-23T10:00:00Z",
    created_by: "ci-runner",
  }),
  baseline: {
    monthly: 1543,
    range: { low: 1543, high: 1543 },
    coverage: 0.98,
    unpriced: 1,
    assumed: 0,
    first_bottleneck: null,
    hidden_monthly: 0,
    hidden_items: [],
    hidden_count: 0,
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
};
