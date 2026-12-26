/**
 * Shapes of a project's history: scans on branches, what changed between two of them, the
 * deployments that make up the system, load versions and one action's request flow.
 *
 * Written by hand from the server's API description. Money is a number here: the server sends
 * decimal text, and lib/api/history-source.ts reads it. A missing price stays null, never 0.
 */
import type { Schema } from "./paths";
import type {
  Framework,
  GraphView,
  JSONValue,
  Provider,
  Scales,
  ScalingChange,
  ScanSummary,
} from "./types";

/** Why a step moved the price; `packages/core/src/stackweight/history/model.py` explains each. */
export type StepKind = "add" | "remove" | "change" | "follow" | "load" | "price" | "priced";

export interface Author {
  name: string;
  kind: "user" | "agent";
}

/** Where a Kubernetes deployment runs. */
export type Platform = "eks" | "aks" | "gke" | "self_managed";

/** One part of the system that is deployed by itself. */
export interface Deployment {
  name: string;
  root: string;
  framework: Framework;
  providers: Provider[];
  platform: Platform | null;
  /** `copy`: a test or staging copy, with a total of its own that is never added to the live one. */
  role: "live" | "copy";
  copy_of: string | null;
  /** The scan it was carried over from, because it could not be read this time. */
  kept_from: string | null;
}

export interface ScanCounts {
  added: number;
  changed: number;
  removed: number;
  resources: number;
}

/** What every scan carries besides its results: where it sits in the history. */
export interface ScanPlace {
  /** First seven characters of the content's hash; empty while it is being read. */
  short_id: string;
  message: string | null;
  branch: string;
  /** Ids of the scans it follows: none, one, or two for a merge. */
  parents: string[];
  tags: string[];
  live: boolean;
  author: Author;
  deployments: Deployment[];
  /** Users it can hold before the first limit is reached; null without a load definition. */
  holds_users: number | null;
  /** Users its own load asked for, whatever the load says today. */
  needs_users: number | null;
  counts: ScanCounts | null;
  base_framework: Framework | null;
}

export type BranchState = "open" | "merged" | "closed";

export interface Branch {
  id: string;
  name: string;
  head: ScanSummary | null;
  /** The scan it started from; null for the first branch. */
  from: string | null;
  from_number: number | null;
  /** Scans on it since it started. */
  scans: number;
  ahead: number;
  behind: number;
  /** Its price against the main branch. */
  delta_usd: number | null;
  holds_users: number | null;
  state: BranchState;
  merged_into: string | null;
  merged_number: number | null;
  protected: boolean;
}

export interface ScanRow {
  kind: "scan";
  scan: ScanSummary;
  /** Against its first parent; null for the first scan or when either side has no price. */
  delta_usd: number | null;
  headline: string;
  total_usd: number | null;
  /** Whether the comparison with its parent is worked out; `none` for a first scan. */
  comparison: "none" | "working" | "ready" | "failed";
}

/** Something between two scans that moved the price without a change in the code. */
export interface EventRow {
  /** `settings`: which deployments count, or who owns a shared part. */
  kind: "load" | "prices" | "update" | "settings";
  id: string;
  at: string;
  title: string;
  detail: string;
  by: string;
  delta_usd: number | null;
}

export type HistoryRow = ScanRow | EventRow;

export interface HistoryPage {
  branches: Branch[];
  rows: HistoryRow[];
  /** Cursor of the next page of older rows. */
  next: string | null;
}

export type ChartMetric = "price" | "load";

export interface ChartPoint {
  ref: string;
  /** Null for what isn't a scan. */
  number: number | null;
  kind: "scan" | EventRow["kind"];
  at: string;
  branch: string;
  value: number | null;
  title: string | null;
}

export interface HistoryChart {
  points: ChartPoint[];
  /** Users the busiest scenario asks for. */
  needs: number | null;
}

/* ---------- What changed between two versions ---------- */

export interface AttributeChange {
  name: string;
  /** Null: the setting isn't there. */
  before: JSONValue;
  after: JSONValue;
  file: string | null;
  line: number | null;
}

export interface Step {
  id: string;
  kind: StepKind;
  address: string | null;
  label: string;
  title: string;
  why: string;
  usd: number | null;
  /** The id of the edit behind a `follow` step. */
  caused_by: string | null;
  attributes: AttributeChange[];
  file: string | null;
  line: number | null;
  deployment: string | null;
  /** How many resources it stands for. */
  count: number;
}

export type ChangeStatus = "added" | "removed" | "changed" | "follows" | "same";

export interface ResourceChange {
  address: string;
  before_address: string | null;
  label: string;
  type: string;
  provider: Provider;
  deployment: string | null;
  status: ChangeStatus;
  before_usd: number | null;
  after_usd: number | null;
  attributes: AttributeChange[];
  /** Ids of the steps on this resource. */
  steps: string[];
}

export interface Limit {
  address: string;
  /** The resources, when several share the work. `address` is then their group or the first. */
  members?: string[];
  label: string;
  dimension: string;
  /** The limit in words, such as "writes per second". */
  title: string;
  /** Share of the capacity in use; 1 is full. */
  used: number;
  demand: number | null;
  capacity: number | null;
  unit: string;
}

export interface Capacity {
  /** Users the scenario asks for. */
  users: number;
  holds_users: number | null;
  first: Limit | null;
  /** The fullest first. */
  limits: Limit[];
  hours_over: number | null;
}

export interface LoadFix {
  step: string | null;
  title: string;
  why: string;
  address: string;
  label: string;
  /** False when it made a part fuller. */
  helps: boolean;
  before: Limit[];
  after: Limit[];
  holds_before: number | null;
  holds_after: number | null;
  usd: number | null;
}

export interface LoadScene {
  name: string;
  before: Capacity;
  after: Capacity;
  fixes: LoadFix[];
  /** Load of each hour as a share of the peak; absent when the scenario has no day. */
  day?: number[] | null;
}

export interface DeploymentChange {
  name: string;
  status: "added" | "removed" | "changed" | "same";
  framework_before: Framework | null;
  framework_after: Framework | null;
  before_usd: number | null;
  after_usd: number | null;
}

export interface ChangeSide {
  total_usd: number;
  /** Share of the resources that have a price, 0 to 1. */
  coverage: number;
  resources: number;
  /** What has no price, and what has a part without one. */
  unpriced: string[];
  /** Those of `unpriced` that are priced but for a part. */
  partly_priced?: string[];
  /** What the code asks for that was not read or is not known, so no figure holds it. */
  left_out?: string[];
  frameworks: Framework[];
}

export interface MissingPrices {
  provider: string;
  /** Null when there is no price list of the provider at all. */
  service: string | null;
  charges: number;
}

export interface Change {
  before: ChangeSide;
  after: ChangeSide;
  delta_usd: number;
  same_inputs: boolean;
  /** They always add up to `delta_usd`. */
  steps: Step[];
  resources: ResourceChange[];
  deployments: DeploymentChange[];
  /** Parts that scale differently, those that can cost most first. */
  scaling?: ScalingChange[];
  scenes: LoadScene[];
  match: { matched: number; renamed: number; only_before: number; only_after: number };
  summary: string;
  /** What differs and has no known price; `delta_usd` leaves it out. */
  not_known?: string[];
  /** The services that no price list holds, on either side. */
  missing_prices?: MissingPrices[];
  /** Some steps stand for several edits, because there were too many to price one by one. */
  grouped: boolean;
}

/** A change that the server is still working out. */
export interface ChangePending {
  job: string;
  /** 0 to 1; null before the first report. */
  progress: number | null;
}

export type ChangeAnswer =
  { state: "done"; change: Change } | ({ state: "pending" } & ChangePending);

export interface CodeLine {
  op: " " | "+" | "-";
  text: string;
  step_ids: string[];
  /** What the line did to the price; null when it has no effect of its own. */
  usd: number | null;
}

export interface CodeHunk {
  before_start: number;
  after_start: number;
  lines: CodeLine[];
}

export interface CodeFile {
  path: string;
  status: "added" | "removed" | "changed";
  hunks: CodeHunk[];
  usd: number | null;
}

export interface CodeChange {
  /** `settings`: rebuilt from the settings the scan holds, because no code was sent. */
  source: "files" | "settings";
  files: CodeFile[];
}

/** Traffic between two parts at the peak, on both sides. */
export interface TrafficChange {
  source: string;
  target: string;
  unit: string;
  before_per_s: number | null;
  after_per_s: number | null;
}

/** Both versions on one graph: every resource once, with what happened to it. */
export interface DiagramChange extends GraphView {
  changes: Record<
    string,
    {
      status: ChangeStatus;
      before_usd: number | null;
      after_usd: number | null;
      deployment: string | null;
    }
  >;
  /** Only edges that aren't in both versions. */
  edge_changes: Record<string, "added" | "removed">;
  traffic: TrafficChange[];
  /** The users `traffic` is for. */
  traffic_users: number | null;
}

/* ---------- One resource through the scans ---------- */

/** One scan of the branch, or something between two that moved the price, seen from one resource. */
export interface ResourceVersion {
  id: string;
  kind: "scan" | EventRow["kind"];
  /** The scan it was in; for an event, the newest one at the time. */
  scan: string;
  /** Null for an event. */
  number: number | null;
  branch: string;
  author: Author;
  at: string;
  usd: number | null;
  status: ChangeStatus;
  title: string;
  attributes: AttributeChange[];
}

export interface ResourceLife {
  address: string;
  /** Oldest first. */
  versions: ResourceVersion[];
}

/* ---------- Deployments ---------- */

export interface DeploymentView extends Deployment {
  usd: number | null;
  resources: number;
  /** The cluster a Kubernetes deployment was put on in the settings. */
  cluster: string | null;
  /** What it takes from other deployments. */
  uses: { deployment: string; address: string; label: string }[];
  /** What scales in it. */
  scaling?: Scales[];
}

/** The same real thing, declared by several deployments. */
export interface Overlap {
  /** The resource that counts. */
  address: string;
  label: string;
  /** The deployment it counts in. */
  owner: string;
  choices: { deployment: string; address: string }[];
  reason: string;
  /** Whether a person chose the owner. */
  decided: boolean;
  usd: number | null;
}

/** Data that goes from one cloud to another. */
export interface Crossing {
  source: string;
  target: string;
  gb_month: number;
  delay_ms: number | null;
  usd: number | null;
}

export interface SystemView {
  /** The live system, without copies. */
  total_usd: number | null;
  /** Free allowances and account-wide charges; with the deployments and crossings it makes the total. */
  shared_usd: number | null;
  /** The number of the scan it is read from. */
  scan: number | null;
  scan_id: string | null;
  read_at: string | null;
  /** Version of the settings, sent back when saving them. */
  version: number;
  settings: SystemSettings;
  deployments: DeploymentView[];
  overlaps: Overlap[];
  crossings: Crossing[];
}

/** The owner of something that is two things after all. */
export const BOTH = "both";

export interface SystemSettings {
  roles: Record<string, "live" | "copy">;
  copy_of: Record<string, string>;
  order: string[];
  /** A cluster's address, or `eks`, `aks`, `gke` or `self_managed`. */
  clusters: Record<string, string>;
  /** Deployment names by the address they own, or `both`. */
  owners: Record<string, string>;
  /** Names for deployments, by the folder they are read from. */
  names: Record<string, string>;
}

/* ---------- Load versions and request flow ---------- */

export interface DiffLine {
  op: " " | "+" | "-";
  text: string;
}

export interface LoadVersion {
  id: string;
  /** The definition set it belongs to. */
  set: string;
  version: number;
  message: string | null;
  at: string;
  author: Author;
  lines: DiffLine[];
  /** Numbers of the scans worked out with it. */
  used_by: number[];
  delta_usd: number | null;
  holds_before: number | null;
  holds_after: number | null;
  current: boolean;
}

/** Two load versions, and what going from one to the other does to the newest scan. */
export interface LoadChange {
  before: number;
  after: number;
  lines: DiffLine[];
  keys: { key: string; before: string | null; after: string | null }[];
  /** The scan both were tried on. */
  scan: number | null;
  before_usd: number | null;
  after_usd: number | null;
  delta_usd: number | null;
  holds_before: number | null;
  holds_after: number | null;
}

/** One thing an action sets off, or one crossing between clouds. */
export interface FlowHop {
  id: string;
  parent: string | null;
  level: number;
  kind: "resource" | "crossing";
  address: string | null;
  label: string;
  deployment: string | null;
  provider: Provider | null;
  /** How many times it happens for one event of the action. */
  calls: number;
  per_s: number;
  detail: string;
  /** Share of its fullest limit at the peak, everything included. */
  used: number | null;
  limit: Limit | null;
  delay_ms: number | null;
  /** Whether the user waits for it. */
  waits: boolean;
  usd: number | null;
  /** Paid for whether it is busy or not. */
  fixed: boolean;
}

/** One number of the load definition that the flow follows. */
export interface FlowInput {
  name: string;
  title: string;
  value: number;
  default: number;
  unit: string | null;
}

export interface RequestFlow {
  actions: string[];
  action: string;
  title: string;
  scale: number;
  /** How often the action happens at the peak. */
  per_s: number;
  inputs: FlowInput[];
  hops: FlowHop[];
  total_usd: number | null;
  /** Everything it sets off together, a second. */
  calls_per_s: number;
  /** Ids of the hops over their limit, the fullest first. */
  over: string[];
  notes: string[];
  /** How long whoever starts it waits while nothing queues; null when nobody does. */
  waited_ms: number | null;
  /** How long its answers take at the peak; null when the flow is tried at another rate. */
  answer: Schema<"ActionLatency"> | null;
  /** Labels of what has a part without a price, so the total is at least what it says. */
  unpriced: string[];
}

/** What to try the flow with: every number left out keeps the definition's value. */
export interface FlowTry {
  scale: number;
  inputs: Record<string, number>;
}

/* ---------- Merges, restores and signing in from a terminal ---------- */

export interface MergeConflict {
  /** A deployment's name, or `load`. */
  what: string;
  detail: string;
  ours: string;
  theirs: string;
}

export interface MergeResult {
  conflicts: MergeConflict[];
  change: Change | null;
  scan: ScanSummary | null;
}

export type MergeChoices = Record<string, "ours" | "theirs">;

/** A terminal waiting behind a short code. */
export interface DeviceRequest {
  client_name: string;
  client_ip: string | null;
  asked_at: string;
  expires_at: string;
  /** The account signs in with a code from an app, so this needs one too. */
  needs_totp: boolean;
  /** It also asks to change projects. */
  asks_changes: boolean;
  /** The person's role lets them allow that. */
  may_change: boolean;
}

export interface DeviceAnswer {
  code: string;
  approve: boolean;
  /** Let it change projects too; only when it asked. */
  changes?: boolean | undefined;
  totp?: string | undefined;
}

/** A terminal signed in as this person. */
export interface ConnectedTerminal {
  id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  /** It may change projects, not only send and read scans. */
  changes: boolean;
}
