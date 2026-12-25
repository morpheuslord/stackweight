/** Fixture-backed HistorySource for mock mode: the sample shop in lib/mocks/history. */
import {
  changeBetween,
  codeBetween,
  diagramBetween,
  eventRows,
  holdsOf,
  lifeOf,
  sum,
  totalOf,
} from "../mocks/history/engine";
import { EVENTS, SCANS } from "../mocks/history/data";
import {
  addLoadVersion,
  branches,
  branchView,
  headOf,
  lineage,
  loadChange,
  loadVersions,
  merge,
  resolve,
  restore,
  saveSettings,
  sharePhoto,
  systemView,
} from "../mocks/history/state";
import { mockProjects, mockScans } from "../mocks/projects";
import { delay, problem } from "./mock-account";
import type { HistorySource } from "./history-source";
import type { ChartPoint, ConnectedTerminal, HistoryRow, ScanSummary, SystemView } from "./types";

/** The one project of the sample that has a history. */
const PROJECT = "prj_7f3a";
const NO_SYSTEM: SystemView = {
  total_usd: null,
  shared_usd: null,
  scan: null,
  scan_id: null,
  read_at: null,
  version: 1,
  settings: { roles: {}, copy_of: {}, order: [], clusters: {}, owners: {}, names: {} },
  deployments: [],
  overlaps: [],
  crossings: [],
};

const terminals: ConnectedTerminal[] = [
  {
    id: "key_laptop",
    name: "stackweight on cj-laptop",
    created_at: "2026-12-02T10:12:00Z",
    last_used_at: "2026-12-24T18:40:00Z",
    expires_at: "2027-03-02T10:12:00Z",
    changes: false,
  },
];

/** The code to type on /activate in mock mode. */
export const MOCK_DEVICE_CODE = "KXPL-7Q2M";

const missing = (what: string) => problem(404, "Not Found", `${what} was not found.`);

function mustFind(ref: string): number {
  const n = resolve(ref);
  if (n === null) throw missing(`"${ref}"`);
  return n;
}

function row(scan: ScanSummary): HistoryRow {
  const s = SCANS.find((x) => x.n === scan.number);
  const parent = s?.parents[0];
  const total = scan.status === "done" ? (scan.monthly ?? null) : null;
  return {
    kind: "scan",
    scan,
    headline: s?.headline ?? "",
    total_usd: total,
    delta_usd: total === null || parent === undefined ? null : total - totalOf(parent),
    comparison: parent === undefined ? "none" : total === null ? "working" : "ready",
  };
}

const when = (r: HistoryRow) => (r.kind === "scan" ? r.scan.created_at : r.at);

function rows(events: boolean): HistoryRow[] {
  const all = [...mockScans.map(row), ...(events ? eventRows() : [])].sort((a, b) =>
    when(b).localeCompare(when(a)),
  );
  return all;
}

function chartPoints(metric: "price" | "load"): ChartPoint[] {
  const scans = mockScans
    .filter((s) => s.status === "done")
    .map((s): ChartPoint => ({
      ref: s.id,
      number: s.number,
      kind: "scan",
      at: s.created_at,
      branch: s.branch,
      value: metric === "price" ? s.monthly : (holdsOf(s.number) ?? s.holds_users),
      title: s.name ?? s.message,
    }));
  if (metric === "load") return scans.sort((a, b) => a.at.localeCompare(b.at));
  // The price between scans 14 and 19 on main, as each event moved it.
  let price = totalOf(14);
  const events = EVENTS.map((e): ChartPoint => {
    price += sum(e.steps.map((x) => x.d));
    return {
      ref: e.id,
      number: null,
      kind: e.kind,
      at: e.at,
      branch: "main",
      value: price,
      title: `${e.title}: ${e.detail}`,
    };
  });
  return [...scans, ...events].sort((a, b) => a.at.localeCompare(b.at));
}

const PAGE = 50;

export const mockHistory: HistorySource = {
  history: (projectId, filter = {}) => {
    if (projectId !== PROJECT) {
      const only = mockProjects.find((p) => p.id === projectId)?.latest_scan;
      return delay({
        branches: [],
        rows: only
          ? [
              {
                kind: "scan" as const,
                scan: only,
                headline: "The starting point",
                total_usd: only.monthly,
                delta_usd: null,
                comparison: "none" as const,
              },
            ]
          : [],
        next: null,
      });
    }
    const all = rows(filter.events ?? true).filter(
      (r) =>
        !filter.branch ||
        (r.kind === "scan" ? r.scan.branch === filter.branch : filter.branch === "main"),
    );
    const start = filter.cursor ? Number(filter.cursor) || 0 : 0;
    const size = filter.limit ?? PAGE;
    return delay({
      branches: branches.map(branchView),
      rows: all.slice(start, start + size),
      next: start + size < all.length ? String(start + size) : null,
    });
  },
  chart: (projectId, metric) =>
    delay({
      points: projectId === PROJECT ? chartPoints(metric) : [],
      needs: projectId === PROJECT ? 1000 : null,
    }),
  change: async (_projectId, from, to, sameInputs) =>
    delay({
      state: "done",
      change: changeBetween(mustFind(from), mustFind(to), sameInputs),
    }),
  code: async (_projectId, from, to) => delay(codeBetween(mustFind(from), mustFind(to))),
  diagram: async (_projectId, from, to) => delay(diagramBetween(mustFind(from), mustFind(to))),
  resource: async (_projectId, address, branch) => {
    const life = lifeOf(address, lineage(headOf(branch ?? "main")));
    if (!life) throw missing(address);
    return delay(life);
  },

  branches: (projectId) => delay(projectId === PROJECT ? branches.map(branchView) : []),
  createBranch: async (_projectId, name, from) => {
    if (branches.some((b) => b.name === name))
      throw problem(409, "Conflict", `There is a branch called ${name} already.`, "branch_exists");
    const b = {
      id: `br_${name}`,
      name,
      from: mustFind(from),
      state: "open" as const,
    };
    branches.splice(1, 0, b);
    return delay(branchView(b));
  },
  updateBranch: async (branchId, patch) => {
    const b = branches.find((x) => x.id === branchId);
    if (!b) throw missing("The branch");
    if (b.protected && patch.state)
      throw problem(409, "Conflict", `${b.name} is the main line and can't be closed.`);
    if (patch.name && patch.name !== b.name) {
      if (branches.some((x) => x.name === patch.name))
        throw problem(409, "Conflict", `There is a branch called ${patch.name} already.`);
      for (const s of SCANS) if (s.line === b.name) s.line = patch.name;
      for (const s of mockScans) if (s.branch === b.name) s.branch = patch.name;
      b.name = patch.name;
    }
    if (patch.state) b.state = patch.state;
    return delay(branchView(b));
  },
  deleteBranch: async (branchId) => {
    const i = branches.findIndex((x) => x.id === branchId);
    if (i < 0) throw missing("The branch");
    branches.splice(i, 1);
    await delay(null);
  },
  merge: async (_projectId, r) =>
    delay(
      merge(r.from, r.into, r.message, r.choices ?? {}, r.dryRun ?? false),
      r.dryRun ? 200 : 300,
    ),
  tag: async (_projectId, name, scan) => {
    const n = mustFind(scan);
    for (const s of mockScans) {
      s.tags = s.tags.filter((t) => t !== name);
      if (s.number === n) s.tags = [...s.tags, name];
      if (name === "live") s.live = s.number === n;
    }
    await delay(null);
  },
  untag: async (_projectId, name) => {
    for (const s of mockScans) {
      s.tags = s.tags.filter((t) => t !== name);
      if (name === "live") s.live = false;
    }
    await delay(null);
  },
  restore: async (_projectId, scan, branch, message) =>
    delay(restore(mustFind(scan), branch, message), 300),

  deployments: (projectId) => delay(projectId === PROJECT ? systemView() : NO_SYSTEM),
  saveDeployments: async (_projectId, next, version) => {
    if (version !== systemView().version)
      throw problem(409, "Conflict", "Somebody changed these settings since you opened them.");
    saveSettings(next);
    return delay(systemView());
  },
  flow: (_scanId, _action, attempt) => delay(sharePhoto(attempt), 60),
  loadVersions: (projectId) => delay(projectId === PROJECT ? loadVersions : []),
  loadChange: async (_projectId, from, to) => delay(loadChange(from, to)),
  restoreLoad: async (v) => {
    addLoadVersion(`Bring back v${String(v.version)}`, v.lines);
    await delay(null);
  },

  device: async (code) => {
    if (code.toUpperCase().replaceAll(" ", "") !== MOCK_DEVICE_CODE)
      throw problem(
        404,
        "Not Found",
        "No terminal is waiting for this code. Check it, or run the command again.",
      );
    return delay({
      client_name: "stackweight on build-server",
      client_ip: "203.0.113.24",
      asked_at: "2026-12-25T09:55:00Z",
      expires_at: "2026-12-25T10:05:00Z",
      needs_totp: false,
      asks_changes: true,
      may_change: true,
    });
  },
  answerDevice: async (a) => {
    if (a.approve)
      terminals.unshift({
        id: "key_build",
        name: "stackweight on build-server",
        created_at: "2026-12-25T10:00:00Z",
        last_used_at: null,
        expires_at: "2027-03-25T10:00:00Z",
        changes: a.changes ?? false,
      });
    await delay(null);
  },
  terminals: () => delay([...terminals]),
  disconnect: async (id) => {
    terminals.splice(0, terminals.length, ...terminals.filter((t) => t.id !== id));
    await delay(null);
  },
};

/** The newest scan of a branch, for tests. */
export const mockHead = headOf;
