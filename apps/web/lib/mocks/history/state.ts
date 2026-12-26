/**
 * MOCK FIXTURE. What people change in the sample history while the page is open: new scans,
 * branches, tags, merges, load versions and deployment settings. A reload starts over.
 */
import { BOTH } from "../../api/history-types";
import type {
  Branch,
  BranchState,
  DiffLine,
  FlowHop,
  FlowTry,
  LoadChange,
  LoadVersion,
  MergeChoices,
  MergeConflict,
  MergeResult,
  Provider,
  RequestFlow,
  ScanSummary,
  SystemSettings,
  SystemView,
} from "../../api/types";
import { providerLabel } from "../../providers";
import { mockScans } from "../projects";
import { ITEMS, LOAD, SCANS, UPLOAD_STEPS, type MockScan, type MockStep } from "./data";
import {
  changeBetween,
  deploymentPrice,
  deploymentsOf,
  findScan,
  holdsOf,
  pricesOf,
  scanId,
  stepsOf,
  sum,
  toSummary,
  totalOf,
} from "./engine";
import { scales, scalingOf } from "./scaling";

interface MockBranch {
  id: string;
  name: string;
  from: number | null;
  state: BranchState;
  mergedInto?: string;
  mergedNumber?: number;
  protected?: boolean;
}

export const branches: MockBranch[] = [
  { id: "br_main", name: "main", from: null, state: "open", protected: true },
  { id: "br_cdk", name: "cdk", from: 21, state: "open" },
  { id: "br_media", name: "cheaper-media", from: 14, state: "open" },
  {
    id: "br_cache",
    name: "add-cache",
    from: 14,
    state: "merged",
    mergedInto: "main",
    mergedNumber: 19,
  },
];

export const headOf = (name: string): number => {
  const own = SCANS.filter((s) => s.line === name && mockScans.some((m) => m.number === s.n));
  const last = own.reduce((a, s) => Math.max(a, s.n), 0);
  return last || (branches.find((b) => b.name === name)?.from ?? 11);
};

/** A scan's number from an id, a number, a short id, a branch or a tag. */
export function resolve(ref: string): number | null {
  const exists = (n: number | undefined) =>
    n !== undefined && SCANS.some((s) => s.n === n) ? n : null;
  if (branches.some((b) => b.name === ref)) return headOf(ref);
  if (/^#?\d+$/.test(ref)) return exists(Number(ref.replace("#", "")));
  const row = mockScans.find((s) => s.id === ref || s.short_id === ref || s.tags.includes(ref));
  return exists(row?.number);
}

export function lineage(n: number, seen = new Set<number>()): Set<number> {
  if (seen.has(n)) return seen;
  seen.add(n);
  SCANS.find((s) => s.n === n)?.parents.forEach((p) => lineage(p, seen));
  return seen;
}

export function branchView(b: MockBranch): Branch {
  const head = headOf(b.name);
  const main = headOf("main");
  const mine = lineage(head);
  const theirs = lineage(main);
  const scan = mockScans.find((s) => s.number === head) ?? null;
  return {
    id: b.id,
    name: b.name,
    head: scan,
    from: b.from === null ? null : scanId(b.from),
    from_number: b.from,
    scans: SCANS.filter((s) => s.line === b.name).length,
    ahead: b.name === "main" ? 0 : [...mine].filter((n) => !theirs.has(n)).length,
    behind: b.name === "main" ? 0 : [...theirs].filter((n) => !mine.has(n)).length,
    delta_usd: b.name === "main" ? null : totalOf(head) - totalOf(main),
    holds_users: holdsOf(head),
    state: b.state,
    merged_into: b.mergedInto ?? null,
    merged_number: b.mergedNumber ?? null,
    protected: b.protected ?? false,
  };
}

/** Adds a scan to the history and to the scan list. */
export function record(
  part: Pick<MockScan, "line" | "msg" | "parents" | "steps"> & Partial<MockScan>,
): ScanSummary {
  const n = Math.max(...SCANS.map((s) => s.n), ...mockScans.map((s) => s.number)) + 1;
  const parent = part.parents[0] ? findScan(part.parents[0]) : null;
  const count = (kind: MockStep["kind"]) => part.steps.filter((x) => x.kind === kind).length;
  const scan: MockScan = {
    n,
    by: "CJ",
    userId: "usr_cj",
    via: "upload",
    at: new Date(Date.UTC(2026, 11, 25, 9, 30 + SCANS.length)).toISOString(),
    id: ((n * 2654435761) >>> 0).toString(16).padStart(8, "0").slice(0, 7),
    kind: parent?.kind ?? "terraform",
    coverage: parent?.coverage ?? 1,
    count: (parent?.count ?? 0) + count("add") - count("remove"),
    plus: count("add"),
    mod: count("change"),
    minus: count("remove"),
    headline: headline(part.steps),
    ...part,
  };
  SCANS.push(scan);
  LOAD[n] = { ...(LOAD[part.parents[0] ?? 0] ?? {}) };
  const row = toSummary(scan);
  mockScans.unshift(row);
  return row;
}

function headline(steps: MockStep[]): string {
  const top = [...steps]
    .filter((s) => s.d)
    .sort((a, b) => Math.abs(b.d ?? 0) - Math.abs(a.d ?? 0))
    .slice(0, 3);
  if (!top.length) return "Nothing moved the price";
  return top
    .map((s) => {
      const d = s.d ?? 0;
      return `${ITEMS[s.item]?.label ?? s.item} ${d > 0 ? "+" : "−"}$${String(Math.abs(d))}`;
    })
    .join(", ");
}

export function recordUpload(branch: string, message: string | null, fresh: boolean): ScanSummary {
  const parent = headOf(branch);
  const v = pricesOf(parent);
  const usable = UPLOAD_STEPS.filter((s) => (s.kind === "remove" ? s.item in v : !(s.item in v)));
  return record({
    line: branch,
    msg: message ?? "New upload",
    parents: fresh ? [] : [parent],
    steps: usable.map((s) => ({ ...s, id: `${s.id}-${String(SCANS.length)}` })),
  });
}

const opposite = (steps: (MockStep & { scan: number })[], tag: string): MockStep[] =>
  [...steps].reverse().map((s) => ({
    ...s,
    id: `${tag}-${s.id}`,
    d: s.d === null ? null : -s.d,
    kind: s.kind === "add" ? "remove" : s.kind === "remove" ? "add" : s.kind,
    title: s.kind === "add" ? s.title.replace("added", "removed") : `${s.title}, undone`,
  }));

export function restore(n: number, line: string, message: string | undefined): ScanSummary {
  const head = headOf(line);
  const back = changeBetween(head, n, true).steps.map((s): MockStep => ({
    id: `r${String(SCANS.length)}-${s.id}`,
    kind: s.kind,
    item: Object.keys(ITEMS).find((i) => ITEMS[i]?.address === s.address) ?? "db",
    d: s.usd,
    title: s.title,
    why: s.why,
  }));
  const row = record({
    line,
    msg: message ?? `Bring back scan #${String(n)}`,
    parents: [head],
    steps: back,
  });
  LOAD[row.number] = { ...(LOAD[n] ?? {}) };
  return Object.assign(row, { holds_users: holdsOf(n) });
}

export function merge(
  from: string,
  into: string,
  message: string,
  choices: MergeChoices,
  dryRun: boolean,
): MergeResult {
  const ours = headOf(into);
  const theirs = headOf(from);
  const A = lineage(ours);
  const B = lineage(theirs);
  const edits = (own: Set<number>, other: Set<number>, head: number) =>
    [...stepsOf(head).values()].filter(
      (s) => own.has(s.scan) && !other.has(s.scan) && !["load", "price", "priced"].includes(s.kind),
    );
  const mine = edits(A, B, ours);
  const other = edits(B, A, theirs);
  const where = (s: MockStep) => ITEMS[s.item]?.deployment ?? "base";
  const both = [...new Set(mine.map(where))].filter((d) => other.some((s) => where(s) === d));
  const conflicts: MergeConflict[] = both.map((d) => ({
    what: d,
    detail: `${d} changed on both branches since they parted.`,
    ours: mine
      .filter((s) => where(s) === d && s.kind !== "follow")
      .map((s) => s.title)
      .join(", "),
    theirs: other
      .filter((s) => where(s) === d && s.kind !== "follow")
      .map((s) => s.title)
      .join(", "),
  }));
  const open = conflicts.filter((c) => !(c.what in choices));
  if (open.length && !dryRun) return { conflicts: open, change: null, scan: null };
  const steps = both.flatMap((d) => {
    const losing = choices[d] === "theirs" ? mine : other;
    return opposite(
      losing.filter((s) => where(s) === d),
      `m${String(SCANS.length)}`,
    );
  });
  const row = record({ line: into, msg: message, parents: [ours, theirs], steps });
  LOAD[row.number] = { ...(LOAD[both.length ? ours : theirs] ?? {}) };
  Object.assign(row, { holds_users: holdsOf(row.number) });
  const change = changeBetween(ours, row.number);
  if (dryRun) {
    SCANS.pop();
    mockScans.shift();
    return { conflicts, change, scan: null };
  }
  const b = branches.find((x) => x.name === from);
  if (b) Object.assign(b, { state: "merged", mergedInto: into, mergedNumber: row.number });
  return { conflicts: [], change, scan: row };
}

/* ---------- deployments ---------- */

const settings: SystemSettings = {
  roles: { staging: "copy" },
  copy_of: {},
  order: ["base", "photos", "reports", "feed", "staging"],
  clusters: {},
  owners: { "aws_sqs_queue.events": "base" },
  names: {},
};
let settingsVersion = 3;

export function saveSettings(next: SystemSettings): void {
  Object.assign(settings, structuredClone(next));
  settingsVersion++;
}

const taken = (item: string) => ({
  deployment: "base",
  address: ITEMS[item]?.address ?? item,
  label: ITEMS[item]?.label ?? item,
});
const USES: Record<string, ReturnType<typeof taken>[]> = {
  photos: [taken("queue"), taken("s3")],
  reports: [taken("s3"), taken("db")],
  feed: [taken("queue"), taken("db")],
};

const MEDIA = "aws_s3_bucket.media";
const EVENTS_QUEUE = "aws_sqs_queue.events";

const CROSSINGS = [
  { source: "aws", target: "azure", gb_month: 484, usd: 53, delay_ms: 6 },
  { source: "azure", target: "aws", gb_month: 145, usd: 17, delay_ms: 6 },
  { source: "aws", target: "gcp", gb_month: 5, usd: 1, delay_ms: 3 },
];

export function systemView(): SystemView {
  const head = headOf("main");
  const v = pricesOf(head);
  const media = v.s3 ?? 0;
  const owner = settings.owners[MEDIA] ?? "base";
  const price = (name: string) => {
    let usd = deploymentPrice(v, name);
    if (owner === "reports" && name === "base") usd -= media;
    // A second bucket holds only the reports.
    if (name === "reports") usd += owner === "reports" ? media : owner === BOTH ? 23 : 0;
    return usd;
  };
  const live = deploymentsOf(head).map((d) => ({
    ...d,
    role: settings.roles[d.name] ?? d.role,
    usd: price(d.name),
    resources: { base: 34, photos: 9, reports: 3, feed: 6 }[d.name] ?? 0,
    cluster: settings.clusters[d.name] ?? null,
    uses: USES[d.name] ?? [],
    scaling: scalingOf(head, d.name),
  }));
  const staging = {
    name: "staging",
    root: "envs/staging",
    framework: "terraform" as const,
    providers: ["aws" as const],
    platform: null,
    role: settings.roles.staging ?? ("copy" as const),
    copy_of: settings.copy_of.staging ?? null,
    kept_from: null,
    usd: 212,
    resources: 28,
    cluster: null,
    uses: [],
    scaling: [
      scales("aws_autoscaling_group.api", {
        unit: "instances",
        by: "target tracking",
        now: 1,
        low: 1,
        high: 2,
        triggers: [{ kind: "rule" as const, text: "CPU over 60%" }],
      }),
    ],
  };
  const rank = (name: string) => {
    const i = settings.order.indexOf(name);
    return i < 0 ? settings.order.length : i;
  };
  const all = [...live, staging].sort((a, b) => rank(a.name) - rank(b.name));
  const overlaps = [
    {
      address: MEDIA,
      label: "media",
      owner,
      choices: [
        { deployment: "base", address: MEDIA },
        { deployment: "reports", address: "aws_s3_bucket.report_media" },
      ],
      reason: "both are the bucket dating-app-media",
      decided: MEDIA in settings.owners,
      usd: media,
    },
    {
      address: EVENTS_QUEUE,
      label: "events",
      owner: settings.owners[EVENTS_QUEUE] ?? "base",
      choices: [
        { deployment: "base", address: EVENTS_QUEUE },
        { deployment: "reports", address: "aws_sqs_queue.report_events" },
      ],
      reason: "both are the queue dating-app-events",
      decided: EVENTS_QUEUE in settings.owners,
      usd: v.queue ?? 0,
    },
  ];
  return {
    shared_usd: 0,
    total_usd: sum(all.filter((d) => d.role === "live").map((d) => d.usd)) + (v.xc ?? 0),
    scan: head,
    scan_id: scanId(head),
    read_at: "2026-12-24T18:40:00Z",
    version: settingsVersion,
    settings: structuredClone(settings),
    deployments: all,
    // Two things after all are no overlap any more.
    overlaps: overlaps.filter((o) => o.owner !== BOTH),
    crossings: v.xc ? CROSSINGS : [],
  };
}

/* ---------- load versions and flow ---------- */

const by = (name: string) => ({ name, kind: "user" as const });

export const loadVersions: LoadVersion[] = [
  {
    id: "dsv_5",
    set: "ds_1",
    version: 5,
    at: "2026-12-24T15:02:00Z",
    author: by("Asha R"),
    message: "Sharing a photo carries on into photos and feed",
    lines: [{ op: "+", text: "share_photo.then: resizer (3 sizes), feed (25 followers)" }],
    used_by: [20, 21, 22],
    delta_usd: 16,
    holds_before: 1410,
    holds_after: 1410,
    current: true,
  },
  {
    id: "dsv_4",
    set: "ds_1",
    version: 4,
    at: "2026-12-22T11:20:00Z",
    author: by("Dev K"),
    message: "Fewer photos per user",
    lines: [
      { op: "-", text: "images_per_user: 1" },
      { op: "+", text: "images_per_user: 0.8" },
    ],
    used_by: [19],
    delta_usd: -21,
    holds_before: 1410,
    holds_after: 1410,
    current: false,
  },
  {
    id: "dsv_3",
    set: "ds_1",
    version: 3,
    at: "2026-12-18T08:40:00Z",
    author: by("CJ"),
    message: "Plan for the evening peak",
    lines: [
      { op: "-", text: "peak_factor: 1.5" },
      { op: "+", text: "peak_factor: 2" },
    ],
    used_by: [13, 14, 15, 16, 17, 18],
    delta_usd: 0,
    holds_before: 640,
    holds_after: 480,
    current: false,
  },
  {
    id: "dsv_2",
    set: "ds_1",
    version: 2,
    at: "2026-12-09T14:05:00Z",
    author: by("Asha R"),
    message: "Users share photos",
    lines: [{ op: "+", text: "images_per_user: 1" }],
    used_by: [12],
    delta_usd: null,
    holds_before: null,
    holds_after: null,
    current: false,
  },
  {
    id: "dsv_1",
    set: "ds_1",
    version: 1,
    at: "2026-12-02T10:50:00Z",
    author: by("Dev K"),
    message: "Browsing and messages",
    lines: [
      { op: "+", text: "users: 1000" },
      { op: "+", text: "messages_per_user: 1" },
    ],
    used_by: [11],
    delta_usd: null,
    holds_before: null,
    holds_after: null,
    current: false,
  },
];

/** Puts a new load version on top; the sample keeps its prices. */
export function addLoadVersion(message: string, lines: LoadVersion["lines"]): void {
  const version = (loadVersions[0]?.version ?? 0) + 1;
  loadVersions.forEach((v) => (v.current = false));
  loadVersions.unshift({
    id: `dsv_${String(version)}`,
    set: "ds_1",
    version,
    at: "2026-12-25T10:00:00Z",
    author: by("CJ"),
    message,
    lines,
    used_by: [],
    delta_usd: null,
    holds_before: null,
    holds_after: null,
    current: true,
  });
}

/** Going from one load version to another, tried on the newest scan of main. */
export function loadChange(from: number, to: number): LoadChange {
  const between = loadVersions
    .filter((v) => v.version > Math.min(from, to) && v.version <= Math.max(from, to))
    .sort((a, b) => a.version - b.version);
  const back = to < from;
  const lines = between
    .flatMap((v) => v.lines)
    .map((l): DiffLine => (back ? { ...l, op: l.op === "+" ? "-" : "+" } : l));
  const scan = headOf("main");
  const usd = sum(between.map((v) => v.delta_usd)) * (back ? -1 : 1);
  const total = totalOf(scan);
  const key = (l: DiffLine) => l.text.split(":")[0] ?? l.text;
  const value = (op: string, k: string) =>
    lines
      .find((l) => l.op === op && key(l) === k)
      ?.text.split(":")
      .slice(1)
      .join(":")
      .trim() ?? null;
  return {
    before: from,
    after: to,
    lines,
    keys: [...new Set(lines.map(key))].map((k) => ({
      key: k,
      before: value("-", k),
      after: value("+", k),
    })),
    scan,
    before_usd: back ? total - usd : total - usd,
    after_usd: total,
    delta_usd: usd,
    holds_before: 1410,
    holds_after: 1410,
  };
}

interface Part {
  id: string;
  parent: string | null;
  item: string;
  detail: (sizes: number, followers: number) => string;
  /** Times it happens for one photo. */
  calls: (sizes: number, followers: number) => number;
  usd: (scale: number, sizes: number, followers: number) => number;
  used?: (scale: number, sizes: number, followers: number) => number;
  limit?: string;
  level: number;
  waits?: boolean;
  fixed?: boolean;
  label?: string;
}

const one = () => 1;

/** The sample action, with the figures the approved design shows at its own numbers. */
const PHOTO: (
  | Part
  | {
      id: string;
      parent: string;
      to: Provider;
      level: number;
      ms: number;
      detail: Part["detail"];
      usd: Part["usd"];
    }
)[] = [
  {
    id: "alb",
    parent: null,
    item: "alb",
    level: 0,
    waits: true,
    detail: () => "1 request",
    calls: one,
    usd: (x) => x,
    used: (x) => 0.216 + 0.004 * x,
    limit: "new connections",
  },
  {
    id: "api",
    parent: "alb",
    item: "api1",
    label: "api",
    level: 1,
    waits: true,
    detail: () => "1 call",
    calls: one,
    usd: (x) => 9 * x,
    used: (x) => 0.67 + 0.04 * x,
    limit: "CPU",
  },
  {
    id: "media",
    parent: "api",
    item: "s3",
    level: 2,
    waits: true,
    detail: () => "1 file, 100 KB",
    calls: one,
    usd: (x) => 14 * x,
  },
  {
    id: "events",
    parent: "api",
    item: "queue",
    level: 2,
    waits: true,
    detail: () => "1 message",
    calls: one,
    usd: (x) => 4 * x,
  },
  {
    id: "x1",
    parent: "events",
    to: "azure",
    level: 3,
    ms: 6,
    detail: () => "100 KB for each photo",
    usd: (x) => 53 * x,
  },
  {
    id: "resize",
    parent: "events",
    item: "resize",
    level: 3,
    detail: (z) => `${String(z)} runs, one for each size`,
    calls: (z) => z,
    usd: (x, z) => (61 * x * z) / 3,
    used: (x, z) => (0.48 * x * z) / 3,
    limit: "runs at once",
  },
  {
    id: "thumbs",
    parent: "resize",
    item: "thumbs",
    level: 4,
    detail: () => "1 write for each size",
    calls: (z) => z,
    usd: (x, z) => (38 * x * z) / 3,
    used: (x, z) => (0.12 * x * z) / 3,
    limit: "request units",
  },
  {
    id: "x2",
    parent: "resize",
    to: "aws",
    level: 4,
    ms: 6,
    detail: () => "a small file for each size, 10 KB",
    usd: (x, z) => (17 * x * z) / 3,
  },
  {
    id: "small",
    parent: "resize",
    item: "s3",
    level: 4,
    detail: () => "1 smaller file for each size",
    calls: (z) => z,
    usd: (x, z) => (7 * x * z) / 3,
  },
  {
    id: "x3",
    parent: "events",
    to: "gcp",
    level: 3,
    ms: 3,
    detail: () => "1 KB for each photo",
    usd: (x) => x,
  },
  {
    id: "feed",
    parent: "events",
    item: "feed",
    level: 3,
    detail: (_z, f) => `${String(f)} followers told`,
    calls: (_z, f) => f,
    usd: () => 49,
    used: (x, _z, f) => (0.62 * x * f) / 25,
    limit: "CPU",
    fixed: true,
  },
  {
    id: "save",
    parent: "events",
    item: "db",
    level: 3,
    detail: () => "1 write for all of them",
    calls: one,
    usd: (x) => 5 * x,
    used: (x) => 0.52 + 0.01 * x,
    limit: "writes per second",
  },
];

export function sharePhoto(attempt: FlowTry = { scale: 1, inputs: {} }): RequestFlow {
  const x = attempt.scale;
  const sizes = attempt.inputs.photo_sizes ?? 3;
  const followers = attempt.inputs.followers ?? 25;
  const photos = 4 * x;
  const hops = PHOTO.map((p): FlowHop => {
    const usd = p.usd(x, sizes, followers);
    const common = {
      id: p.id,
      parent: p.parent,
      level: p.level,
      detail: p.detail(sizes, followers),
      usd,
    };
    if ("to" in p)
      return {
        ...common,
        kind: "crossing",
        address: null,
        label: `to ${providerLabel(p.to)}`,
        deployment: null,
        provider: p.to,
        calls: 1,
        per_s: 0,
        used: null,
        limit: null,
        delay_ms: p.ms,
        waits: false,
        fixed: false,
      };
    const item = ITEMS[p.item];
    const used = p.used?.(x, sizes, followers) ?? null;
    const label = p.label ?? item?.label ?? p.item;
    const address = p.id === "api" ? "aws_instance.api[*]" : (item?.address ?? null);
    const calls = p.calls(sizes, followers);
    return {
      ...common,
      kind: "resource",
      address,
      label,
      deployment: item?.deployment ?? null,
      provider: item?.provider ?? null,
      calls,
      per_s: calls * photos,
      used,
      limit:
        used === null || !p.limit
          ? null
          : {
              address: address ?? "",
              label,
              dimension: p.limit,
              title: p.limit,
              used,
              demand: null,
              capacity: null,
              unit: "",
            },
      delay_ms: null,
      waits: p.waits ?? false,
      fixed: p.fixed ?? false,
    };
  });
  return {
    actions: ["share_photo"],
    action: "share_photo",
    title: "Share a photo",
    scale: x,
    per_s: photos,
    inputs: [
      {
        name: "photo_sizes",
        title: "Sizes the resizer makes",
        value: sizes,
        default: 3,
        unit: null,
      },
      {
        name: "followers",
        title: "Followers told about each photo",
        value: followers,
        default: 25,
        unit: null,
      },
    ],
    hops,
    total_usd: sum(hops.map((h) => h.usd)),
    calls_per_s: hops.reduce((a, h) => a + h.per_s, 0),
    over: hops
      .filter((h) => (h.used ?? 0) > 1)
      .sort((a, b) => (b.used ?? 0) - (a.used ?? 0))
      .map((h) => h.id),
    notes: [],
    waited_ms: 48,
    answer: null,
    unpriced: [],
  };
}
