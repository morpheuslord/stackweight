/**
 * MOCK FIXTURE. Adds up the sample history (data.ts) into the answers of the history
 * endpoints: totals, steps between any two scans, load scenes, diffs and the diagram.
 */
import type {
  AttrValue,
  Capacity,
  Change,
  ChangeStatus,
  CodeChange,
  CodeFile,
  Deployment,
  DiagramChange,
  EventRow,
  GraphResource,
  JSONValue,
  Limit,
  LoadFix,
  LoadScene,
  ResourceLife,
  ResourceVersion,
  ScanSummary,
  Step,
} from "../../api/types";
import {
  BASE,
  CODE,
  DAY,
  DEPLOYMENTS,
  EDGES,
  EVENTS,
  FIXES,
  ITEMS,
  LOAD,
  SCANS,
  SCENARIOS,
  type MockScan,
  type MockStep,
} from "./data";
import { scalingBetween } from "./scaling";

export type Prices = Record<string, number | null>;

const NO_CODE = new Set(["load", "price", "priced"]);
const EVENT_STEPS = EVENTS.flatMap((e) => e.steps);

export const scanId = (n: number): string => `scan_${String(n)}`;

export function findScan(n: number): MockScan {
  const s = SCANS.find((x) => x.n === n);
  if (!s) throw new Error(`no mock scan ${String(n)}`);
  return s;
}

/** Every step from the first scan to this one, in order, each once. */
export function stepsOf(n: number, seen = new Map<string, MockStep & { scan: number }>()) {
  const s = SCANS.find((x) => x.n === n);
  if (!s) return seen;
  s.parents.forEach((p) => stepsOf(p, seen));
  s.steps.forEach((x) => seen.set(x.id, { ...x, scan: s.n }));
  return seen;
}

/** What each part costs in a scan; `today` adds the load and price changes it came before. */
export function pricesOf(n: number, today = false): Prices {
  const all = stepsOf(n);
  const v = new Map(Object.entries(BASE));
  for (const x of all.values()) {
    if (x.kind === "remove") v.delete(x.item);
    else v.set(x.item, x.d === null ? null : (v.get(x.item) ?? 0) + x.d);
  }
  if (today)
    for (const x of EVENT_STEPS)
      if (!all.has(x.id) && v.has(x.item)) v.set(x.item, (v.get(x.item) ?? 0) + (x.d ?? 0));
  return Object.fromEntries(v);
}

export const sum = (values: Iterable<number | null>): number =>
  [...values].reduce<number>((a, b) => a + (b ?? 0), 0);
export const totalOf = (n: number, today = false): number => sum(Object.values(pricesOf(n, today)));
export const unpricedOf = (v: Prices): string[] =>
  Object.keys(v)
    .filter((k) => v[k] === null)
    .map((k) => ITEMS[k]?.label ?? k);

export function deploymentsOf(n: number): Deployment[] {
  const v = pricesOf(n);
  const base = DEPLOYMENTS.base;
  const out: Deployment[] = [];
  const plain = (name: string, framework?: MockScan["kind"]) => {
    const d = DEPLOYMENTS[name];
    if (!d) return;
    const { regions: _r, about: _a, ...rest } = d;
    out.push({ ...rest, ...(framework ? { framework } : {}) });
  };
  if (base) plain("base", findScan(n).kind);
  if ("resize" in v) plain("photos");
  if ("report" in v) plain("reports");
  if ("feed" in v) plain("feed");
  return out;
}

/* ---------- load ---------- */

const PARTS: Record<string, { label: string; items: string[]; address: string }> = {
  db: { label: "db primary", items: ["db"], address: "aws_db_instance.main" },
  api: { label: "api", items: ["api1", "api2", "api3"], address: "aws_instance.api[*]" },
  nata: { label: "nat-a", items: ["nata"], address: "aws_nat_gateway.a" },
  alb: { label: "alb", items: ["alb"], address: "aws_lb.public" },
  cache: {
    label: "session cache",
    items: ["cache"],
    address: "aws_elasticache_cluster.sessions",
  },
  resize: {
    label: "photo resizer",
    items: ["resize"],
    address: "azurerm_linux_function_app.resizer",
  },
  feed: { label: "feed service", items: ["feed"], address: "kubernetes_deployment.feed" },
};

type Loads = Record<string, number>;

function limitOf(key: string, percent: number, users: number): Limit {
  const [part = "", title = ""] = key.split("|");
  return {
    address: PARTS[part]?.address ?? part,
    label: PARTS[part]?.label ?? part,
    dimension: title.replaceAll(" ", "_"),
    title,
    used: Math.round((percent * users) / 1000) / 100,
    demand: null,
    capacity: null,
    unit: "",
  };
}

const limitsOf = (load: Loads, users: number): Limit[] =>
  Object.entries(load)
    .map(([k, v]) => limitOf(k, v, users))
    .sort((a, b) => b.used - a.used);

const holds = (load: Loads): number | null => {
  const top = Math.max(0, ...Object.values(load));
  return top ? Math.round(10_000 / top) * 10 : null;
};
export const holdsOf = (n: number): number | null => holds(LOAD[n] ?? {});

function capacity(load: Loads, users: number): Capacity {
  const limits = limitsOf(load, users);
  const first = limits[0] ?? null;
  return {
    users,
    holds_users: holds(load),
    first,
    limits,
    hours_over: first ? DAY.filter((h) => h * first.used > 1).length : null,
  };
}

/** Every scan this one builds on, itself included. */
function lineage(n: number, seen = new Set<number>()): Set<number> {
  seen.add(n);
  SCANS.find((x) => x.n === n)?.parents.forEach((p) => {
    if (!seen.has(p)) lineage(p, seen);
  });
  return seen;
}

function fixesBetween(a: number, b: number, users: number): LoadFix[] {
  const A = lineage(a);
  const B = lineage(b);
  const undone = [...A].filter((n) => !B.has(n)).sort((x, y) => y - x);
  const done = [...B].filter((n) => !A.has(n)).sort((x, y) => x - y);
  let load: Loads = { ...(LOAD[a] ?? {}) };
  const out: LoadFix[] = [];
  const push = (n: number, f: (typeof FIXES)[number][number], next: Loads, undo: boolean) => {
    const keys = Object.keys(f.to);
    const pick = (l: Loads) => keys.filter((k) => k in l).map((k) => limitOf(k, l[k] ?? 0, users));
    out.push({
      step: stepFor(n, f.item),
      title: undo ? `${f.title}, undone` : f.title,
      why: undo ? `Undoes scan #${String(n)}` : f.why,
      address: ITEMS[f.item]?.address ?? f.item,
      label: ITEMS[f.item]?.label ?? f.item,
      helps: undo ? !f.helps : f.helps,
      before: pick(load),
      after: pick(next),
      holds_before: holds(load),
      holds_after: holds(next),
      usd: undo ? -f.usd : f.usd,
    });
    load = next;
  };
  for (const n of undone)
    for (const f of [...(FIXES[n] ?? [])].reverse()) {
      const before = LOAD[findScan(n).parents[0] ?? 0] ?? {};
      const next = new Map(Object.entries(load));
      for (const k of Object.keys(f.to)) {
        const v = before[k];
        if (v === undefined) next.delete(k);
        else next.set(k, v);
      }
      push(n, f, Object.fromEntries(next), true);
    }
  for (const n of done) for (const f of FIXES[n] ?? []) push(n, f, { ...load, ...f.to }, false);
  return out;
}

const stepFor = (n: number, item: string): string | null =>
  findScan(n).steps.find((x) => x.item === item && !NO_CODE.has(x.kind))?.id ?? null;

export function scenesBetween(a: number, b: number): LoadScene[] {
  return SCENARIOS.map(([name, users]) => ({
    name,
    before: capacity(LOAD[a] ?? {}, users),
    after: capacity(LOAD[b] ?? {}, users),
    fixes: fixesBetween(a, b, users),
    day: DAY,
  }));
}

/* ---------- what changed ---------- */

const FLIP: Record<string, string> = {
  "db primary made smaller": "db primary made bigger",
  "db primary made bigger": "db primary made smaller",
};

function undo(x: MockStep & { scan: number }): MockStep & { scan: number } {
  return {
    ...x,
    d: x.d === null ? null : -x.d,
    kind: x.kind === "add" ? "remove" : x.kind === "remove" ? "add" : x.kind,
    title:
      x.kind === "add"
        ? x.title.replace("added", "not there")
        : x.kind === "remove"
          ? x.title.replace("removed", "still there")
          : (FLIP[x.title] ?? `${x.title}, undone`),
    why: `Undoes scan #${String(x.scan)}`,
  };
}

/** "instance_class: a to b" as an attribute change. */
function attributeOf(x: MockStep): Step["attributes"] {
  const m = /^(\w+): (.+) to (.+)$/.exec(x.why);
  if (!m) return [];
  const [file, line] = (x.at ?? "").split(":");
  return [
    {
      name: m[1] ?? "",
      before: m[2] ?? null,
      after: m[3] ?? null,
      file: file || null,
      line: line ? Number(line) : null,
    },
  ];
}

function toStep(x: MockStep, all: MockStep[]): Step {
  const item = ITEMS[x.item];
  const [file, line] = (x.at ?? "").split(":");
  return {
    id: x.id,
    kind: x.kind,
    address: item?.address ?? null,
    label: item?.label ?? x.item,
    title: x.title,
    why: x.why,
    usd: x.d,
    caused_by: x.from ? (all.find((o) => o.title === x.from)?.id ?? null) : null,
    attributes: attributeOf(x),
    file: file || null,
    line: line ? Number(line) : null,
    deployment: item?.deployment ?? null,
    count: 1,
  };
}

function rawSteps(a: number, b: number, today: boolean): (MockStep & { scan: number })[] {
  const A = stepsOf(a);
  const B = stepsOf(b);
  const va = pricesOf(a, today);
  const vb = pricesOf(b, today);
  const steps = [
    ...[...B.values()].filter((x) => !A.has(x.id)),
    ...[...A.values()].filter((x) => !B.has(x.id)).map(undo),
  ];
  if (!today) return steps;
  return steps
    .filter((x) => !NO_CODE.has(x.kind))
    .map((x) => {
      if ((x.kind !== "add" && x.kind !== "remove") || (x.item in va && x.item in vb)) return x;
      const extra = sum(EVENT_STEPS.filter((e) => e.item === x.item).map((e) => e.d));
      return extra ? { ...x, d: (x.d ?? 0) + (x.kind === "add" ? extra : -extra) } : x;
    });
}

const STATUS: Record<Step["kind"], ChangeStatus> = {
  add: "added",
  remove: "removed",
  change: "changed",
  follow: "follows",
  load: "follows",
  price: "follows",
  priced: "follows",
};
const ORDER: ChangeStatus[] = ["added", "changed", "removed", "follows", "same"];

function side(n: number, v: Prices) {
  return {
    total_usd: sum(Object.values(v)),
    coverage: findScan(n).coverage,
    resources: findScan(n).count,
    unpriced: unpricedOf(v),
    frameworks: deploymentsOf(n).map((d) => d.framework),
  };
}

export function changeBetween(a: number, b: number, today = false): Change {
  const va = pricesOf(a, today);
  const vb = pricesOf(b, today);
  const raw = rawSteps(a, b, today);
  const steps = raw.map((x) => toStep(x, raw));
  const items = [...new Set([...Object.keys(va), ...Object.keys(vb)])];
  const resources = items
    .map((i) => {
      const mine = raw.filter((x) => x.item === i);
      const edited = mine.find((x) => x.kind === "change") ?? mine[0];
      const status: ChangeStatus = !(i in va)
        ? "added"
        : !(i in vb)
          ? "removed"
          : edited
            ? STATUS[edited.kind === "add" || edited.kind === "remove" ? "change" : edited.kind]
            : "same";
      const item = ITEMS[i];
      return {
        address: item?.address ?? i,
        before_address: null,
        label: item?.label ?? i,
        type: item?.type ?? "",
        provider: item?.provider ?? ("aws" as const),
        deployment: item?.deployment ?? null,
        status,
        before_usd: va[i] ?? null,
        after_usd: vb[i] ?? null,
        attributes: mine.flatMap(attributeOf),
        steps: mine.map((x) => x.id),
      };
    })
    .sort((x, y) => ORDER.indexOf(x.status) - ORDER.indexOf(y.status));
  const names = [...new Set([...deploymentsOf(a), ...deploymentsOf(b)].map((d) => d.name))];
  const before = side(a, va);
  const after = side(b, vb);
  return {
    before,
    after,
    delta_usd: after.total_usd - before.total_usd,
    same_inputs: today,
    steps,
    resources,
    deployments: names.map((name) => {
      const x = deploymentsOf(a).find((d) => d.name === name);
      const y = deploymentsOf(b).find((d) => d.name === name);
      const p = deploymentPrice(va, name);
      const q = deploymentPrice(vb, name);
      return {
        name,
        status: !x
          ? "added"
          : !y
            ? "removed"
            : x.framework !== y.framework || p !== q
              ? "changed"
              : "same",
        framework_before: x?.framework ?? null,
        framework_after: y?.framework ?? null,
        before_usd: x ? p : null,
        after_usd: y ? q : null,
      };
    }),
    scaling: scalingBetween(a, b),
    scenes: scenesBetween(a, b),
    match: {
      matched: items.filter((i) => i in va && i in vb).length,
      renamed: 0,
      only_before: items.filter((i) => i in va && !(i in vb)).length,
      only_after: items.filter((i) => !(i in va) && i in vb).length,
    },
    summary: "",
    grouped: false,
  };
}

export const deploymentPrice = (v: Prices, name: string): number =>
  sum(
    Object.entries(v)
      .filter(([i]) => ITEMS[i]?.deployment === name && !(name === "base" && i === "xc"))
      .map(([, d]) => d),
  );

/* ---------- code ---------- */

export function codeBetween(a: number, b: number): CodeChange {
  const A = lineage(a);
  const B = lineage(b);
  const every = [...stepsOf(a).values(), ...stepsOf(b).values()];
  const usd = (ids: string) =>
    sum(ids.split("+").map((id) => every.find((x) => x.id === id)?.d ?? 0));
  const files = (scans: number[], undoing: boolean): CodeFile[] =>
    scans.flatMap((n) =>
      (CODE[n] ?? []).map((f) => {
        const lines = f.lines.map(([sign, text, ids]) => {
          const op = undoing ? (sign === "+" ? "-" : sign === "-" ? "+" : sign) : sign;
          return {
            op: op as " " | "+" | "-",
            text,
            step_ids: ids ? ids.split("+") : [],
            usd: ids === undefined ? null : ids === "" ? 0 : usd(ids) * (undoing ? -1 : 1),
          };
        });
        return {
          path: f.path,
          status: f.isNew ? (undoing ? "removed" : "added") : "changed",
          hunks: [{ before_start: f.at, after_start: f.at, lines }],
          usd: sum(lines.map((l) => l.usd)),
        };
      }),
    );
  const down = (x: number, y: number) => y - x;
  return {
    source: "settings",
    files: [
      ...files([...B].filter((n) => !A.has(n)).sort(down), false),
      ...files([...A].filter((n) => !B.has(n)).sort(down), true),
    ],
  };
}

/* ---------- diagram ---------- */

const attr = (value: JSONValue): AttrValue => ({
  value,
  source: "code",
  reason: null,
  origin: null,
});
const nowhere: AttrValue = { value: null, source: "unknown", reason: "not placed", origin: null };

function node(i: string): GraphResource | null {
  const x = ITEMS[i];
  if (!x || x.charge) return null;
  return {
    address: x.address,
    provider: x.provider,
    type: x.type,
    name: x.address.split(".").at(-1) ?? x.address,
    mode: "managed",
    label: x.label,
    attributes: {},
    placement: {
      region: x.region ? attr(x.region) : nowhere,
      network_id: x.network ? attr(x.network) : nowhere,
      zone: x.zone ? attr(x.zone) : nowhere,
      subnet_id: nowhere,
    },
    conditional: false,
    source_ref: null,
    derived: null,
    free: false,
    security_groups: [],
  };
}

const edgesIn = (v: Prices) =>
  EDGES.filter(([a, b]) => a in v && b in v).concat(
    "api3" in v && !("natb" in v) && "nata" in v ? [["api3", "nata"]] : [],
  );

/** Requests a second between two parts at 1,000 users. */
function trafficOf(v: Prices, a: string, b: string): number {
  const apis = ["api1", "api2", "api3"].filter((x) => x in v);
  const share = 1 / Math.max(1, apis.length);
  const cached = "cache" in v;
  if (a === "cdn" && b === "waf") return 2000;
  if (a === "waf") return 2000;
  if (a === "alb") return b === "asg" ? 2000 : 2000 * share;
  if (b === "cache") return a === "asg" ? 2100 : 2100 * share;
  if (b === "db" && (a.startsWith("api") || a === "asg"))
    return (cached ? 2900 : 5000) * (a === "asg" ? 1 : share);
  if (a === "queue") return 4;
  if (a === "resize") return 12;
  if (a === "feed") return 4;
  return 0;
}

export function diagramBetween(a: number, b: number): DiagramChange {
  const change = changeBetween(a, b);
  const va = pricesOf(a);
  const vb = pricesOf(b);
  const both = [...new Set([...Object.keys(ITEMS)])].filter((i) => i in va || i in vb);
  const key = ([x, y]: [string, string]) => `${x}>${y}`;
  const ea = new Set(edgesIn(va).map(key));
  const eb = new Set(edgesIn(vb).map(key));
  const edges = [...new Set([...ea, ...eb])].map((k) => k.split(">") as [string, string]);
  const address = (i: string) => ITEMS[i]?.address ?? i;
  return {
    scan_id: scanId(b),
    resources: both.map(node).filter((x) => x !== null),
    edges: edges.map(([x, y]) => ({
      id: `${x}>${y}`,
      from: address(x),
      to: address(y),
      kind: "data_flow",
      attribute: null,
      billable: null,
      crosses_zone: false,
    })),
    security_groups: [],
    externals: [],
    labels: {
      "ap-south-1": "Mumbai",
      "vpc-0a1f": "vpc main",
      centralindia: "Central India",
      "asia-south1": "Mumbai",
    },
    access: null,
    changes: Object.fromEntries(
      change.resources.map((r) => [
        r.address,
        {
          status: r.status,
          before_usd: r.before_usd,
          after_usd: r.after_usd,
          deployment: r.deployment,
        },
      ]),
    ),
    edge_changes: Object.fromEntries(
      edges
        .map((e) => key(e))
        .filter((k) => !ea.has(k) || !eb.has(k))
        .map((k) => [k, ea.has(k) ? ("removed" as const) : ("added" as const)]),
    ),
    traffic: edges
      .map(([x, y]) => ({
        source: address(x),
        target: address(y),
        unit: y === "db" ? "writes" : "requests",
        before_per_s: ea.has(`${x}>${y}`) ? trafficOf(va, x, y) : null,
        after_per_s: eb.has(`${x}>${y}`) ? trafficOf(vb, x, y) : null,
      }))
      .filter((t) => (t.before_per_s ?? 0) + (t.after_per_s ?? 0) > 0),
    traffic_users: 1000,
  };
}

/* ---------- one resource ---------- */

/** The resource in each scan of a branch, oldest first, as the server tells it. */
export function lifeOf(address: string, line: Set<number>): ResourceLife | null {
  const entry = Object.entries(ITEMS).find(([, x]) => x.address === address);
  if (!entry) return null;
  const [i, item] = entry;
  const versions: ResourceVersion[] = [];
  let before: Prices | null = null;
  for (const s of [...SCANS].filter((x) => line.has(x.n)).sort((x, y) => x.n - y.n)) {
    const v = pricesOf(s.n);
    const was: Prices | null = before;
    before = v;
    const here = i in v;
    const there = was !== null && i in was;
    if (!here && !there) continue;
    const edits = s.steps.filter((x) => x.item === i && x.kind === "change");
    const moved = (v[i] ?? 0) - (was?.[i] ?? 0);
    versions.push({
      id: scanId(s.n),
      kind: "scan",
      scan: scanId(s.n),
      number: s.n,
      branch: s.line,
      author: { name: s.by, kind: s.via === "agent" ? "agent" : "user" },
      at: s.at,
      usd: here ? (v[i] ?? null) : null,
      status: !here
        ? "removed"
        : !there
          ? "added"
          : edits.length
            ? "changed"
            : moved
              ? "follows"
              : "same",
      title: !here
        ? `${item.label} removed`
        : !there
          ? `${item.label} added`
          : edits.length
            ? edits.map((x) => x.title).join(", ")
            : moved
              ? `${item.label} is used ${moved > 0 ? "more" : "less"}`
              : "No change",
      attributes: edits.flatMap(attributeOf),
    });
  }
  return { address, versions };
}

/* ---------- list rows ---------- */

export function toSummary(s: MockScan): ScanSummary {
  const v = pricesOf(s.n);
  const top = limitsOf(LOAD[s.n] ?? {}, 1000)[0];
  const users = holdsOf(s.n);
  return {
    id: scanId(s.n),
    number: s.n,
    name: null,
    label: `Scan #${String(s.n)}`,
    parent_id: null,
    created_by_user_id: s.via === "upload" ? s.userId : null,
    source: s.via,
    status: "done",
    stack_kind: deploymentsOf(s.n).length > 1 ? "mixed" : s.kind,
    resource_count: s.count,
    monthly: sum(Object.values(v)),
    unpriced: unpricedOf(v).length,
    coverage: s.coverage,
    first_bottleneck: top
      ? { label: top.label, at: `${(users ?? 0).toLocaleString("en-US")} users`, util: top.used }
      : null,
    error: null,
    created_at: s.at,
    created_by: s.by,
    short_id: s.id,
    message: s.msg,
    branch: s.line,
    parents: s.parents.map(scanId),
    tags: s.live ? ["live"] : [],
    live: s.live ?? false,
    author: { name: s.by, kind: s.via === "agent" ? "agent" : "user" },
    deployments: deploymentsOf(s.n),
    holds_users: users,
    needs_users: users === null ? null : 1000,
    counts: { added: s.plus, changed: s.mod, removed: s.minus, resources: s.count },
    base_framework: s.kind,
  };
}

export function eventRows(): EventRow[] {
  return EVENTS.map((e) => ({
    kind: e.kind,
    id: e.id,
    at: e.at,
    title: e.title,
    detail: e.detail,
    by: e.by,
    delta_usd: sum(e.steps.map((x) => x.d)),
  }));
}
