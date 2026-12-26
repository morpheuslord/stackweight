/**
 * MOCK FIXTURE. Three examples whose parts scale, each played through a day: a shop with the
 * usual kinds (servers, pods and nodes, tasks, a function, databases and a table), one with the
 * others (machines under tasks, prepared functions, Jobs, app plans, units, database nodes) and a
 * platform of 200 parts. The JSON files hold what the real engine answers for them
 * (`python tools/web/mock_scaling.py`), and load on first use.
 */
import { toEvaluation, toGraph } from "../api/adapters";
import type { Schema } from "../api/paths";
import type { DefinitionSet, Evaluation, GraphView, Project, Scenario } from "../api/types";
import { lone } from "./lone-scan";

interface Answers {
  definitions: string;
  graph: unknown;
  access: unknown;
  evaluation: object;
}

interface Example {
  project: Project;
  scan: string;
  scenarios: Scenario[];
  load: () => Promise<Answers>;
}

const DAY_MS = 180;

function example(
  slug: string,
  about: { summary: string; parts: number; monthly: number; peak: number; at: string },
  load: () => Promise<Answers>,
): Example {
  const scan = `scan_${slug}`;
  return {
    scan,
    load,
    scenarios: [
      {
        id: `scn_${slug}`,
        scan_id: scan,
        name: "Baseline",
        is_baseline: true,
        version: "1",
        overrides: {},
        toggles: {},
        added_resources: [],
        unknown_fills: { attributes: {}, variables: {} },
        pricing_adjustments: null,
        load_inputs: {
          drivers: {},
          peak_factor: about.peak,
          definition_set_version_id: `dsv_${slug}`,
          scale: 1,
          time_profile: null,
        },
      },
    ],
    project: {
      id: `prj_${slug}`,
      org_id: "org_atlas",
      slug,
      name: slug,
      summary: about.summary,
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
        id: scan,
        number: 1,
        label: "Scan #1",
        created_by_user_id: null,
        source: "agent",
        status: "done",
        stack_kind: "terraform",
        resource_count: about.parts,
        monthly: about.monthly,
        unpriced: 0,
        coverage: 1,
        first_bottleneck: null,
        created_at: about.at,
        created_by: "ci-runner",
      }),
      baseline: {
        monthly: about.monthly,
        range: { low: about.monthly, high: about.monthly },
        coverage: 1,
        unpriced: 0,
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
    },
  };
}

const EXAMPLES: Example[] = [
  example(
    "scaling-shop",
    {
      summary: "Terraform and Kubernetes, every kind of part that scales",
      parts: 31,
      monthly: 1110,
      peak: 2.4,
      at: "2026-12-26T09:00:00Z",
    },
    async () => (await import("./scaling.json")).default,
  ),
  example(
    "scaling-kinds",
    {
      summary: "AWS, Azure, Google Cloud and Kubernetes, the less usual things that scale",
      parts: 23,
      monthly: 752,
      peak: 2.4,
      at: "2026-12-26T08:30:00Z",
    },
    async () => (await import("./kinds.json")).default,
  ),
  example(
    "scaling-fleet",
    {
      summary: "Terraform, 20 services that scale by themselves",
      parts: 203,
      monthly: 9183,
      peak: 3,
      at: "2026-12-26T08:00:00Z",
    },
    async () => (await import("./fleet.json")).default,
  ),
];

export const scalingProjects: Project[] = EXAMPLES.map((e) => e.project);

export const scalingExample = (scanId: string): Example | null =>
  EXAMPLES.find((e) => e.scan === scanId) ?? null;

export const scalingExampleOf = (projectId: string): Example | null =>
  EXAMPLES.find((e) => e.project.id === projectId) ?? null;

export async function exampleGraph(e: Example): Promise<GraphView> {
  const data = await e.load();
  return toGraph(e.scan, data.graph as Schema<"GraphView">, data.access as Schema<"AccessMap">);
}

/** The results are always those of the day the engine played, whatever the scenario asks. */
export async function exampleEvaluation(e: Example, scenarioId: string): Promise<Evaluation> {
  const data = await e.load();
  const out = {
    ...data.evaluation,
    evaluation_id: `ev_${e.scan}`,
    input_hash: e.scan,
    duration_ms: DAY_MS,
    sweep_status: "ready",
  };
  return toEvaluation(
    out as unknown as Schema<"EvaluationOut">,
    scenarioId,
    e.scenarios[0]?.load_inputs.peak_factor ?? 1,
  );
}

export async function exampleDefinitions(e: Example): Promise<DefinitionSet> {
  const data = await e.load();
  return {
    id: `ds_${e.project.slug}`,
    name: e.project.name,
    description: "What people do, and the day that is played.",
    versions: [
      {
        id: `dsv_${e.project.slug}`,
        version: 1,
        created_at: e.project.latest_scan?.created_at ?? "",
        created_by: "CJ",
      },
    ],
    source_yaml: data.definitions,
  };
}
