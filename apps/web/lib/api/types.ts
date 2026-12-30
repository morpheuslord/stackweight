/**
 * TypeScript shapes for the Stackweight HTTP API (spec sections 6.4, 9, 10.4, 11, 13).
 *
 * Account, organisation and access shapes are aliases of the generated OpenAPI types in
 * lib/api/paths.ts. Scans, the graph, estimates, scenarios and definitions are view shapes
 * the screens draw from; lib/api/adapters.ts maps the server's answers onto them.
 */
import type { CalcProgress } from "../progress";
import type { ScanPlace } from "./history-types";
import type { Schema } from "./paths";

export type { Schema };
export type * from "./history-types";

export type JSONValue =
  string | number | boolean | null | JSONValue[] | { [key: string]: JSONValue };

export type Provider =
  | "aws"
  | "azure"
  | "gcp"
  | "cloudflare"
  | "vercel"
  | "netlify"
  | "supabase"
  | "neon"
  | "mongodbatlas"
  | "upstash"
  | "rediscloud"
  | "snowflake"
  | "databricks"
  | "twingate"
  | "tailscale"
  | "kubernetes"
  | "outside";

/** Where a value came from. Every attribute shown in the UI carries one. */
export type Source = Schema<"Source">;

export interface Origin {
  file: string;
  line: number;
}

export interface AttrValue {
  value: JSONValue;
  source: Source;
  /** Required for assumed and unknown. */
  reason: string | null;
  origin: Origin | null;
}

export interface Placement {
  region: AttrValue;
  zone: AttrValue;
  network_id: AttrValue;
  subnet_id: AttrValue;
}

export interface Resource {
  address: string;
  provider: Provider;
  type: string;
  name: string;
  mode: "managed" | "data";
  attributes: Record<string, AttrValue>;
  placement: Placement;
  conditional: boolean;
  source_ref: Origin | null;
}

export type EdgeKind = Schema<"EdgeKind">;

export interface Edge {
  from: string;
  to: string;
  kind: EdgeKind;
  attribute: string | null;
}

export interface UnknownRecord {
  address: string | null;
  attribute: string | null;
  reason: string;
  fillable: boolean;
  variable: string | null;
  depends_on_vars: string[];
}

export interface ParsedStack {
  schema_version: "1.0";
  tool_version: string;
  stack_kind: StackKind;
  created_at: string;
  resources: Resource[];
  edges: Edge[];
  unknowns: UnknownRecord[];
}

export type Framework =
  "terraform" | "ansible" | "cloudformation" | "cdk" | "arm" | "bicep" | "kubernetes";

export type StackKind = Framework | "mixed";

/* ---------- Graph view (GET /scans/{scan_id}/graph) ---------- */

export interface GraphResource extends Resource {
  /** Short display name, for example "api-1". */
  label: string;
  /** Set for nodes added by catalog expansion rules (standby, per-zone nodes). */
  derived: { parent: string; rule_id: string } | null;
  /** Free types are collapsed into a chip until expanded. */
  free: boolean;
  security_groups: string[];
}

export interface GraphEdge extends Edge {
  id: string;
  /** Billable network path, priced by hidden-cost rules. */
  billable: "cross_zone" | "nat" | "egress" | null;
  crosses_zone: boolean;
}

export interface SecurityGroup {
  address: string;
  label: string;
  members: string[];
}

/** Something outside the stack that sends or receives load (people, third-party APIs). */
export interface ExternalNode {
  id: string;
  label: string;
  kind: "actor" | "service";
}

export interface GraphView {
  scan_id: string;
  resources: GraphResource[];
  edges: GraphEdge[];
  security_groups: SecurityGroup[];
  externals: ExternalNode[];
  /** Display names for network ids, zone ids and regions. */
  labels: Record<string, string>;
  /** Who can reach what, from the stack's own rules; null when it could not be read. */
  access: AccessMap | null;
  /** The running cloud over this scan, once it was read. Never needed for anything else. */
  security?: Schema<"SecurityMap"> | null;
}

/* ---------- Access (GET /scans/{scan_id}/access) ---------- */

export type AccessMap = Schema<"AccessMap">;
export type Reach = Schema<"Reach">;
export type ReachLevel = Schema<"ReachLevel">;
export type RolePermission = Schema<"RolePermission">;
export type PrivateWay = Schema<"PrivateWay">;
export type AccessFinding = Schema<"Finding">;
/** Whether the stack's rules allow one step the load takes. */
export type PathCheck = Schema<"PathCheck">;

/* ---------- Estimate (section 9) ---------- */

export type PricingState = "priced" | "priced_with_assumptions" | "free" | "excluded" | "unpriced";

/** A usage figure worked out from the stack and its load, with the range to expect. */
export type UsageFigure = Schema<"UsageFigure">;

export interface LineItem {
  address: string;
  component_id: string;
  description: string;
  quantity: number | null;
  unit: string;
  unit_price: number | null;
  monthly: number | null;
  category: "fixed" | "usage" | "hidden";
  sku: string | null;
  snapshot_id: string | null;
  sources: Record<string, Source>;
  rule_id: string | null;
  state: PricingState;
  reason: string | null;
  /** Why it has no price, in one plain sentence; null when priced. */
  why: string | null;
  /** Plain name of an adjustment line, such as "AWS free allowance: CloudFront 1 TB data out". */
  label?: string | null;
  /** Set when it rests on usage figures nobody gave: their values, and its cost at their ends. */
  worked_out?: { low: number; high: number; figures: UsageFigure[] } | null;
  /** Set when the price tiers ran once on several items' summed quantity. */
  tier_pool?: { quantity: number; lines: number } | null;
  /** Set when somebody entered this price for the project; what they said of it. */
  own_price?: OwnPriceUsed | null;
  /** Where the data goes that a charge for traffic is for: an address, or "internet". */
  flow_target?: string | null;
}

/** A price that somebody entered for a project, as the server takes it. Decimals are strings. */
export interface OwnPriceIn {
  type: string;
  /** The charge it is for; null for the whole resource, whose unit is an hour or a month. */
  component: string | null;
  /** The only region it counts in; null for every region. */
  region: string | null;
  amount: string;
  unit: string;
  /** How many units the amount buys. */
  per: string;
  currency: string;
  /** Units of the currency for one US dollar; null for US dollars. */
  usd_rate: string | null;
  /** Where the price comes from. */
  note: string;
  /** Whether it wins over a pulled price; otherwise it only fills a gap. */
  replaces: boolean;
}

export interface OwnPrice extends OwnPriceIn {
  id: string;
  entered_by: string | null;
  /** YYYY-MM-DD. */
  entered_on: string | null;
}

/** An own price among those of every project, for instance administrators. */
export interface LibraryOwnPrice extends OwnPrice {
  project_id: string;
  project_name: string;
  organisation: string;
}

/** What a priced line says of the own price it was priced with. */
export interface OwnPriceUsed extends Pick<
  OwnPrice,
  "amount" | "currency" | "unit" | "per" | "note" | "entered_by" | "entered_on"
> {
  instead_of_pulled: boolean;
}

/** Component id of the one line of a resource that has an own price as a whole. */
export const OWN_PRICE_COMPONENT = "own_price";

/** Component id of a free allowance line (a negative line on `adjustment.<provider>`). */
export const FREE_ALLOWANCE_COMPONENT = "adjustment:free_allowance";

/** Why one unpriced line item (or a resource without line items) has no price. */
export type UnpricedNote = Schema<"UnpricedNote">;
export type UnpricedCode = Schema<"UnpricedCode">;

export interface ResourceCost {
  state: PricingState;
  monthly: number;
  reason: string | null;
}

export type LeftOut = Schema<"LeftOut">;

export interface Coverage {
  priced: number;
  priced_with_assumptions: number;
  free: number;
  excluded: number;
  unpriced: number;
  total: number;
  /**
   * How much of the stack is priced: the priced and free resources over all but the excluded.
   * A resource with charges that have no price counts for the share of them that do.
   */
  score: number;
  /** Resources counted as priced that have a charge without a price. */
  partly_priced: number;
  /** Those charges, which the total leaves out. */
  charges_without_price: number;
  /** What the code asks for that was not read or is not known, so the total leaves it out. */
  left_out: LeftOut[];
}

export interface HiddenCost {
  rule_id: string;
  title: string;
  detail: string;
  monthly: number | null;
  /** Set when the cost is already inside another resource's line items. */
  included_in: string | null;
}

export interface Estimate {
  currency: string;
  total_monthly: number;
  range: { low: number; high: number };
  /**
   * The part of the total that rests on usage figures nobody gave, worked out from the stack, with
   * its lowest and highest cost; null when there is none.
   */
  worked_out: { total: number; low: number; high: number } | null;
  /** The total in the organisation's own currency, at the rate it set; null for US dollars. */
  display: { code: string; total: number; rate: string; note: string } | null;
  totals_by_provider: Record<string, number>;
  resources: Record<string, ResourceCost>;
  line_items: LineItem[];
  coverage: Coverage;
  hidden: HiddenCost[];
  /** One note per unpriced line item, and per unpriced resource without items. */
  unpriced_notes: UnpricedNote[];
  /** Cheaper ways to pay for some lines (a flat-rate plan, a free endpoint); not in the total. */
  alternatives: PricingAlternative[];
  /** The month of the stack's life priced: stored data is its start plus the growth up to the middle of this month. */
  month: number;
  /** Where the users are, as a share per edge geography; null when near the stack's region. */
  viewers: Record<string, number> | null;
  /** Kubernetes clusters: the nodes the pods need and what each workload costs. */
  clusters?: ClusterFit[];
}

/** Nodes of one kind in a Kubernetes cluster, as the pods fill them. */
export interface NodePoolFit {
  address: string;
  machine: string | null;
  /** Nodes on average over the day; null when they are not known. */
  nodes: number | null;
  fewest: number | null;
  most: number | null;
  limit: number | null;
  cpu_share: number | null;
  memory_share: number | null;
  monthly: number | null;
  reason: string | null;
}

/** One workload's pods and its share of the nodes' cost. */
export interface WorkloadShare {
  address: string;
  pods: number;
  cpu: number;
  memory_gib: number;
  monthly: number | null;
  note: string | null;
}

export interface ClusterFit {
  address: string;
  /** Who runs it: nobody but the person for "self-managed". */
  service: "eks" | "aks" | "gke" | "self-managed";
  /** The cloud its nodes are on, or "own" for hardware of the person's own. */
  cloud: string;
  pools: NodePoolFit[];
  workloads: WorkloadShare[];
  /** What the nodes cost that no workload asks for. */
  unused_monthly: number | null;
  waiting: { address: string; pods: number; reason: string }[];
  notes: string[];
}

/** Another way to pay for part of a resource's bill, with what it would save. */
export interface PricingAlternative {
  id: string;
  address: string;
  title: string;
  monthly: number;
  replaces: number;
  saving: number;
  explanation: string;
  reference: string;
}

/* ---------- Load (section 10.4) ---------- */

export interface TraceNode {
  label: string;
  value: number | null;
  unit: string;
  expression: string | null;
  source: { label: string; url: string | null } | null;
  children: TraceNode[];
}

export interface Benchmark {
  id: string;
  label: string;
  url: string | null;
}

export interface DimensionLoad {
  dimension: string;
  unit: string;
  demand_expected: number;
  demand_peak: number;
  capacity: number | null;
  utilisation: number | null;
  /** The count that scaling has at the peak, when it is more than the part starts with. */
  instances?: number | null;
  /** Utilisation at the peak with the count it starts with, when scaling adds some. */
  at_start?: number | null;
  benchmark: Benchmark | null;
  /** Why utilisation cannot be assessed, when it cannot. */
  reason: string | null;
  trace: TraceNode | null;
}

export interface ResourceLoad {
  address: string;
  dimensions: DimensionLoad[];
  /**
   * Highest utilisation at peak across dimensions, null when none is assessable. A part that
   * scales has the instances that its scaling adds by then.
   */
  peak_utilisation: number | null;
}

export interface EdgeLoad {
  edge_id: string;
  from: string;
  to: string;
  operation: string;
  ops_per_second: number;
  by_action: Record<string, number>;
  monthly_cost: number | null;
  label: string;
}

export interface Bottleneck {
  rank: number;
  address: string;
  dimension: string;
  /** Utilisation at peak; null when demand meets a capacity of zero (unbounded). */
  utilisation: number | null;
  /** Driver multiplier where utilisation reaches 1.0, null if it never does in the sweep. */
  saturation_scale: number | null;
  /** The users driver at saturation, when the result names it; null otherwise. */
  saturation_driver_value: number | null;
}

export interface DivisionLink {
  /** The driver behind the action, null when the result does not attribute one. */
  driver: string | null;
  action: string;
  resource: string;
  ops_per_second: number;
  monthly_cost: number;
}

export interface Division {
  drivers: string[];
  actions: string[];
  resources: string[];
  links: DivisionLink[];
}

export interface SweepSeries {
  address: string;
  dimension: string;
  utilisation: number[];
}

export interface Sweep {
  driver: string;
  base_value: number;
  scales: number[];
  series: SweepSeries[];
  /** Monthly cost of the priced items at each scale; null where it was not computed or nothing is priced. */
  monthly_cost: (number | null)[];
  /** Resources without a price at each scale, so the cost leaves them out. */
  unpriced?: number[];
}

export interface DriverValue {
  name: string;
  kind: "count" | "rate";
  value: number;
  unit: string;
  per: string | null;
  every: "second" | "minute" | "hour" | "day" | null;
  per_second: number | null;
}

/**
 * Traffic moving from one end to the next along the load definition's relations, summed over
 * relations. An end is a resource address or "internet" (where traffic enters the stack, or
 * leaves it through a gateway).
 */
export interface LoadHop {
  source: string;
  target: string;
  operation: string;
  /** "ops/s" for requests and other counted operations; "B/s", "ms/s", "MB" or "connections" otherwise. */
  unit: string;
  /** Amount at average load, in `unit`. */
  per_second: number;
  by_action: Record<string, number>;
}

/** One step of a request: CPU work, or a call out and its answer. */
export interface RequestStep {
  /** "compute", "db_read", "call" and so on, as the definition writes it. */
  kind: string;
  label: string | null;
  operation: string;
  target: string;
  targets: string[];
  /** The part of requests that run it, 0 to 1. */
  share: number;
  times: number;
  per_second: number;
  /** Milliseconds after the request arrives, and how long it takes when it runs. */
  starts_ms: number;
  time_ms: number;
  send_bytes: number;
  receive_bytes: number;
  scan_bytes: number;
  /** Figures the definition left out: "wait", "size". */
  assumed: string[];
  monthly: number | null;
}

/** One action's request from arrival to reply, per request and at average load. */
export interface RequestPath {
  action: string;
  per_second: number;
  /** The work starts inside the stack (a queue, a schedule) instead of with a client. */
  inside: boolean;
  path: string[][];
  at: string[];
  body_bytes: number;
  reply_bytes: number;
  handler_ms: number;
  compute_ms: number;
  pulled_bytes: number;
  pushed_bytes: number;
  steps: RequestStep[];
  path_monthly: number | null;
  handler_monthly: number | null;
  monthly: number | null;
  per_million: number | null;
  /** What it uses that has a part with no known price: the costs leave it out. */
  unpriced: string[];
  /** Where the rules in the code send it, when they decide that; absent in older results. */
  routes?: RequestRoute[];
}

/** One of the groups that handle an action's requests, and the rules that send them there. */
export interface RequestRoute {
  path: string[][];
  at: string[];
  /** The part of the requests that goes there, 0 to 1. */
  share: number;
  per_second: number;
  /** What sent the request on, outermost first. */
  rules: { source: string; label: string }[];
  /** They are copies, whose answers nobody waits for. */
  is_copy: boolean;
  /** It only gets requests when another group fails. */
  standby: boolean;
  /** What a balancer answers by itself instead of a group. */
  answered: string | null;
  /** Where the requests should go, when nothing in the code is there. */
  missing: string | null;
  monthly: number | null;
}

/** What moves from one platform to another in a month, and what it costs on both sides. */
export interface PlatformTraffic {
  source: string;
  target: string;
  bytes_per_month: number;
  monthly: number;
  /** Part of the path has no known price, so `monthly` leaves it out. */
  unpriced: boolean;
  paths: number;
}

export interface LoadResult {
  drivers: DriverValue[];
  actions: Record<string, number>;
  /** The drivers each action's rate reads, by action. */
  action_drivers: Record<string, string[]>;
  /** Where the traffic goes, hop by hop. */
  hops: LoadHop[];
  peak_factor: number;
  resources: Record<string, ResourceLoad>;
  edges: Record<string, EdgeLoad>;
  bottlenecks: Bottleneck[];
  division: Division;
  sweep: Sweep | null;
  time_profile: { hour: number; factor: number }[] | null;
  /** Each action's request, step by step; empty when the definition spells out none. */
  requests: RequestPath[];
  platforms: PlatformTraffic[];
  /** How long each action takes to answer, at average load and at peak. */
  latency?: Schema<"ActionLatency">[];
  /** Shares that a relation's hop takes from a balancer's rule. */
  hop_shares?: Schema<"HopShare">[];
  /** How the requests of each group behind a balancer reach its instances. */
  balancing?: Schema<"HandedOut">[];
}

/** The load played over time: what breaks, when, why, and what that time costs. */
export type Timeline = Schema<"Timeline">;
export type LoadFinding = Schema<"LoadFinding">;
export type LoadFixAdvice = Schema<"Fix">;
/** How one part scales, before any load is played. */
export type Scales = Schema<"Scales">;
/** One part that scales, through a played load. */
export type ScaleTrack = Schema<"ScaleTrack">;
export type ScaleEvent = Schema<"ScaleEvent">;
/** How the requests of one group reach its instances. */
export type HandedOut = Schema<"HandedOut">;
/** How one part scales in two versions, where that differs. */
export type ScalingChange = Schema<"ScalingChange">;

export interface Evaluation {
  id: string;
  scenario_id: string;
  computed_at: string;
  duration_ms: number;
  /**
   * pending: a sweep is being computed; partial: it is, and `load.sweep` holds its first,
   * coarse points; done: `load.sweep` holds it (or is null when there is no load);
   * not_requested: this evaluation skipped it, ask with `sweep: true`; unavailable: the
   * project has no load definitions, so there is no sweep.
   */
  sweep_status: "pending" | "partial" | "done" | "not_requested" | "unavailable";
  estimate: Estimate;
  load: LoadResult;
  /** Whether the stack's rules allow each step the load takes, where a rule decides. */
  access: PathCheck[];
  /** Null or missing when neither the scenario nor the definition says how the load changes. */
  timeline?: Timeline | null;
  /** Every part that can scale; missing in results from before 1.0.2. */
  scaling?: Scales[];
}

/* ---------- Class suggestion ---------- */

export type ClassBand = "low" | "mid" | "high" | "not_assessable";

/** One bigger class compared with the current one. Unknown figures stay null, never 0. */
export interface ClassOption {
  instance_class: string;
  /** Capacity on the compared dimension; null when no benchmark or published size gives it. */
  capacity: number | null;
  /** Utilisation the current peak demand would give; null without a capacity. */
  util_peak: number | null;
  band: ClassBand;
  meets_target: boolean;
  benchmark_id: string | null;
  /** Monthly cost of the resource with this class; null when not priced. */
  monthly: number | null;
  /** Change from the current monthly cost; null when either price is unknown. */
  delta: number | null;
  /** Why the capacity or the price is unknown. */
  reason: string | null;
}

/** POST /scans/{scan_id}/class-suggestion: a bigger class for one resource, or why none. */
export interface ClassSuggestion {
  address: string;
  attribute: string | null;
  current_class: string | null;
  dimension: string | null;
  unit: string | null;
  demand_peak: number | null;
  current_capacity: number | null;
  current_util_peak: number | null;
  current_monthly: number | null;
  /** Utilisation a suggested class must stay at or under, as a fraction. */
  target: number;
  suggested: ClassOption | null;
  options: ClassOption[];
  reason: string | null;
}

/* ---------- Scenarios (section 11) ---------- */

export interface LoadInputs {
  /** Driver values that replace the definition's, in each driver's own units. */
  drivers: Record<string, number>;
  /** Peak load as a multiple of average; null uses the definition's peak_factor driver, or 1. */
  peak_factor: number | null;
  /** Multiplies every count driver except peak_factor. */
  scale: number;
  definition_set_version_id: string | null;
  /** 24 hourly multipliers of average load that average 1.0; null for a flat day. */
  time_profile: number[] | null;
  /** How the load changes over time, to play it step by step; null uses the definition's own. */
  load_profile?: LoadProfile | null;
}

/** A shape of the load over time, in multiples of its average. Times are seconds. */
export type LoadProfile = Partial<Schema<"LoadProfileDef-Input">> & {
  kind: Schema<"ProfileKind">;
};

export interface Scenario {
  id: string;
  scan_id: string;
  name: string;
  is_baseline: boolean;
  /** Opaque version used with If-Match on PATCH. */
  version: string;
  overrides: Record<string, Record<string, JSONValue>>;
  toggles: Record<string, boolean>;
  added_resources: Resource[];
  unknown_fills: {
    attributes: Record<string, Record<string, JSONValue>>;
    variables: Record<string, JSONValue>;
  };
  /** Monthly usage figures by address and usage key; they win over worked-out ones. */
  usage?: Record<string, Record<string, number>>;
  load_inputs: LoadInputs;
  pricing_adjustments: Record<string, JSONValue> | null;
}

/** Body of POST /scans/{scan_id}/evaluate. */
export type ScenarioInput = Omit<Scenario, "id" | "version" | "is_baseline" | "scan_id">;

export interface ResourceDelta {
  address: string;
  cost_delta: number;
  utilisation_delta: number | null;
}

export interface Comparison {
  base: { scenario_id: string; name: string; total_monthly: number; unpriced: number };
  other: { scenario_id: string; name: string; total_monthly: number; unpriced: number };
  resources: ResourceDelta[];
}

/* ---------- Unknowns (GET /scans/{scan_id}/unknowns) ---------- */

/**
 * Why a value is listed: a variable without a value, an attribute the code leaves open, a note
 * from reading the code, or one that no price or limit reads.
 */
export type UnknownGroupReason = "variable" | "attribute" | "note" | "other";

export interface UnknownItem {
  id: string;
  group: UnknownGroupReason;
  address: string | null;
  attribute: string | null;
  variable: string | null;
  /** The resources whose price or limit depends on it. */
  readers: string[];
  /** What it decides: a price, or only a limit or a count. */
  read_by: "price" | "capacity" | null;
  title: string;
  detail: string;
  fill: { label: string; unit: string | null; kind: "number" | "text" | "count" } | null;
  rescan_hint: string | null;
}

export interface UnknownsView {
  scan_id: string;
  items: UnknownItem[];
}

/* ---------- Projects, scans and access (section 13) ---------- */

/** Permissions as the server names them; Project.my_permissions holds the caller's. */
export type Permission = Schema<"Permission">;

export type ProjectRole = Schema<"ProjectRole">;
export type OrgRole = Schema<"OrgRole">;

/** An organisation the user belongs to, with their role in it (GET /orgs). */
export type Org = Schema<"OrgSummaryOut">;

/** One organisation in full, with the caller's permissions in it (GET /orgs/{id}). */
export type OrgDetail = Schema<"OrgOut">;
export type OrgSettings = Schema<"OrgSettings">;
export type OrgUpdate = Schema<"OrgUpdateIn">;
export type Member = Schema<"MemberOut">;
export type Invite = Schema<"InviteOut">;
export type InviteCreated = Schema<"InviteCreatedOut">;
export type Team = Schema<"TeamOut">;
export type ServerAuditEvent = Schema<"AuditEventOut">;
export type User = Schema<"UserOut">;
export type Session = Schema<"SessionOut">;
export type TotpSetup = Schema<"TotpSetupOut">;
export type InviteAccepted = Schema<"AcceptOut">;

/** The signed-in user and their organisations (GET /auth/me with GET /orgs). */
export interface Me extends User {
  /** Display name, or the part of the email before the @. */
  name: string;
  initials: string;
  orgs: Org[];
  /** An organisation requires a second factor and this session may only set one up. */
  mfa_enrolment_required: boolean;
}

export interface AuditFilter {
  actor_id?: string;
  action?: string;
  /** Matches every action that starts with this, for example "invite." */
  action_prefix?: string;
  target_type?: string;
  target_id?: string;
  /** ISO time: only events after it. */
  after?: string;
  before?: string;
  /** Paging: events older than this event id. */
  before_id?: string;
  limit?: number;
}

/** GET /admin/mail: how this server sends mail. */
export type MailStatus = Schema<"MailStatusOut">;
/** POST /admin/mail/test. */
export type MailTestResult = Schema<"MailTestOut">;

/** A scan as lists show it, with its place in the history (ScanPlace). */
export interface ScanSummary extends ScanPlace {
  id: string;
  /** The scan's number in its project, kept when other scans are deleted. */
  number: number;
  /** The name given to the scan, or null. */
  name: string | null;
  /** The name, or "Scan #<number>". */
  label: string;
  /** The scan whose files were edited to make this one, while it still exists. */
  parent_id: string | null;
  /** Who uploaded it, for "the uploader may delete it"; null for agent scans. */
  created_by_user_id: string | null;
  source: "upload" | "agent" | "merge" | "restore";
  status: "queued" | "parsing" | "evaluating" | "done" | "failed";
  stack_kind: StackKind;
  resource_count: number | null;
  /** The priced part of the total; read it with `unpriced` (costTotal). */
  monthly: number | null;
  /** Resources left unpriced in the latest baseline evaluation. */
  unpriced: number;
  coverage: number | null;
  /**
   * `util` is peak utilisation as a fraction (null when unbounded); absent when the source
   * does not know it. `at` says where it saturates, or the dimension when that is unknown.
   */
  first_bottleneck: { label: string; at: string; util?: number | null } | null;
  error: string | null;
  /** The environment its code was read for; null when nobody picked one. */
  environment?: string | null;
  created_at: string;
  created_by: string;
}

/** One source file of an uploaded scan, as the parser reads it. */
export interface ScanFile {
  path: string;
  size: number;
  /** Small enough and UTF-8 text, so it can be shown and edited. */
  editable: boolean;
}

/** A scan's source files, or why there are none. */
export interface ScanFiles {
  available: boolean;
  /** "agent": the agent sends only the parsed result. "not_kept": the archive is gone. */
  reason: "agent" | "not_kept" | null;
  /** Whether the project keeps uploaded files, so new uploads can be edited. */
  keeps_uploads: boolean;
  editable_limit: number;
  files: ScanFile[];
}

/** Edits that make a new scan from an uploaded scan's files. */
export interface ScanRevision {
  changes: { path: string; content: string }[];
  deleted: string[];
  name: string | null;
  /** Read the files for another environment; "" for none, left out for the scan's own. */
  environment?: string;
}

/** An environment the code has values for, and what they would change about its size. */
export type Environment = Schema<"Environment">;
export type FoundEnvironment = Schema<"FoundEnvironmentOut">;
export type ScanEnvironments = Schema<"ScanEnvironmentsOut">;

/** Upload retention, discounts and commitments (``projects.settings`` on the server). */
export type ProjectSettings = Schema<"ProjectSettings">;
export type Commitment = Schema<"stackweight_server__project_settings__Commitment">;

/** One hidden-cost rule in a baseline summary. `monthly` is null when no item is priced. */
export interface HiddenSummaryItem {
  rule_id: string;
  title: string;
  monthly: number | null;
  /** Some of its items are priced and some are not, so `monthly` is a floor. */
  partial: boolean;
  resources: number;
}

export interface Project {
  id: string;
  org_id: string;
  slug: string;
  name: string;
  summary: string;
  my_role: ProjectRole;
  my_permissions: Permission[];
  latest_scan: ScanSummary | null;
  baseline: {
    monthly: number;
    range: { low: number; high: number };
    coverage: number;
    unpriced: number;
    assumed: number;
    /** `util` is peak utilisation as a fraction (null when unbounded); absent in old data. */
    first_bottleneck: { label: string; detail: string; util?: number | null } | null;
    hidden_monthly: number;
    /** The largest hidden costs found, unknown amounts last; absent in old data. */
    hidden_items?: HiddenSummaryItem[];
    /** How many hidden-cost rules fired in all, listed or not. */
    hidden_count?: number;
    /** When the server evaluated this baseline. */
    evaluated_at?: string;
  } | null;
  last_agent_contact: { key_name: string; at: string; scan_number: number } | null;
  settings: ProjectSettings;
  /** The caller created it or holds a grant on it in their own name (not through a team). */
  mine: boolean;
}

export interface UploadProgress {
  file_name: string;
  size_bytes: number;
  uploaded_bytes: number;
  scan_number: number;
  /** Set once the server accepted the upload and created the scan. */
  scan_id?: string;
  started_at: string;
  stages: { id: string; label: string; state: "done" | "active" | "waiting" }[];
  /** While the server evaluates the baseline: its step, counts and time left. */
  calc?: CalcProgress | null;
}

export interface Grant {
  id: string;
  subject_type: "user" | "team" | "org_role";
  label: string;
  detail: string;
  role: ProjectRole;
  implicit: boolean;
  granted_at: string | null;
  granted_by: string | null;
}

/** What an agent key may do on its project. */
export type AgentKeyScope =
  | "scan.submit"
  | "results.read"
  | "scans.manage"
  | "history.write"
  | "security.scan"
  | "project.settings";

export interface AgentKey {
  id: string;
  name: string;
  prefix: string;
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
  last_used_ip: string | null;
  created_by: string;
  scopes: AgentKeyScope[];
  /** Somebody's own terminal, signed in with `stackweight login`: only they can end it. */
  personal?: boolean;
}

/** Returned once by POST /projects/{id}/agent-keys. The server keeps only a hash. */
export interface CreatedAgentKey extends AgentKey {
  key: string;
}

export interface AuditEvent {
  id: string;
  action: string;
  target: string;
  actor: string;
  at: string;
}

/* ---------- Definitions ---------- */

export interface DefinitionVersion {
  id: string;
  version: number;
  created_at: string;
  /** Who saved it, when known by name. */
  created_by: string | null;
  /** What it changed, in the words of who saved it. */
  message?: string | null;
}

export interface DefinitionSet {
  /** Empty for a project's set before its first save. */
  id: string;
  name: string;
  description: string;
  versions: DefinitionVersion[];
  /** The version `source_yaml` is; a save names it, so it undoes nobody else's unseen. */
  latest?: number;
  source_yaml: string;
}

export interface Diagnostic {
  path: string;
  severity: "error" | "warning";
  message: string;
}

/* ---------- Auth ---------- */

export interface AuthConfig {
  oidc: { enabled: boolean; label: string };
  /** The server can mail a reset link, so the sign-in page offers "Forgot it?". */
  password_reset: boolean;
  /** How long "Keep me signed in" lasts. */
  remember_days: number;
}

/** POST /auth/login: a session, or a challenge for the second factor. */
export type LoginResult = Session | Schema<"MfaChallengeOut">;

/** True when the password was right and the TOTP step comes next. */
export function needsSecondFactor(result: LoginResult): result is Schema<"MfaChallengeOut"> {
  return "mfa_required" in result;
}

/** RFC 9457 problem details. */
export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string;
  /** Machine-readable reason some problems carry, for example "mfa_enrolment_required". */
  code?: string;
  /** Validation errors on a 422. */
  errors?: unknown[];
  /** The newest version of a definition set, with code `not_latest`. */
  latest?: number;
}
