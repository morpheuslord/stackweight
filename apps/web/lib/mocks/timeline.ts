/**
 * MOCK FIXTURE. The sample's load played over time, in the shape of the server's answer: a
 * small stand-in for the engine, with the numbers of the workspace it is shown in.
 */
import type { Evaluation, LoadFinding, LoadProfile, Timeline } from "../api/types";
import { seconds } from "../overtime";

const DAY_S = 86_400;
const POINTS = 96;

/** The load as a multiple of its average at `t` seconds. */
function level(p: LoadProfile, t: number): number {
  const to = p.to ?? 3;
  const at = seconds(p.at) ?? 1800;
  const rise = Math.max(1, seconds(p.rise) ?? 60);
  if (p.kind === "steady") return 1;
  if (p.kind === "day" || p.kind === "week") {
    const peak = p.peak ?? 2;
    const low = p.trough ?? 0.3;
    const off = ((t / 3600 - (p.peak_hour ?? 20) + 36) % 24) - 12;
    const width = off < 0 ? 5.2 : 3.2;
    return low + (peak - low) * Math.exp(-(off * off) / (2 * width * width));
  }
  if (t < at) return 1;
  const up = Math.min(1, (t - at) / rise);
  if (p.kind === "ramp") return 1 + (to - 1) * up;
  if (p.kind === "launch") {
    const half = seconds(p.half_life) ?? 7200;
    return 1 + (to - 1) * up * 0.5 ** (Math.max(0, t - at - rise) / half);
  }
  const hold = seconds(p.hold) ?? 1800;
  const fall = Math.max(1, seconds(p.fall) ?? 300);
  const down = Math.max(0, Math.min(1, (t - at - rise - hold) / fall));
  return 1 + (to - 1) * (up - down);
}

function length(p: LoadProfile): number {
  if (p.kind === "day") return DAY_S;
  if (p.kind === "week") return 7 * DAY_S;
  if (p.kind === "steady") return seconds(p.duration) ?? DAY_S;
  const start = (seconds(p.at) ?? 1800) + (seconds(p.rise) ?? 60);
  if (p.kind === "launch") return start + 5 * (seconds(p.half_life) ?? 7200);
  return start + (seconds(p.hold) ?? 1800) + 3600;
}

const round = (n: number, d = 4) => Math.round(n * 10 ** d) / 10 ** d;

export function timelineMock(e: Evaluation, p: LoadProfile | null | undefined): Timeline | null {
  if (!p) return null;
  const { load, estimate } = e;
  const duration = length(p);
  const step = duration / POINTS;
  const times = Array.from({ length: POINTS }, (_, i) => Math.round(i * step));
  const m = times.map((t) => level(p, t));
  const db = "aws_db_instance.main";
  const share = (address: string) =>
    (load.resources[address]?.peak_utilisation ?? 0.2) / (load.peak_factor || 1);
  const limits: [string, string, string, number][] = [
    [db, "writes", "writes per second of db primary", share(db)],
    ["aws_instance.api", "cpu", "CPU of the api servers", share("aws_instance.api[0]")],
    ["aws_lb.public", "requests", "requests per second of alb", 0.09],
  ];
  const full = limits[0]?.[3] ?? 0.2;
  const over = m.map((x) => Math.max(0, x * full - 1));
  const lost = over.map((x) => (x > 0 ? x / (1 + x) : 0));
  const first = over.findIndex((x) => x > 0);
  const hours = over.filter((x) => x > 0).length * step;
  const top = Math.max(...m);
  const topAt = m.indexOf(top);
  const wait = (x: number) => Math.min(20, 1 / Math.max(0.05, 1 - Math.min(0.95, x * full)));
  const near = (x: number) => x * full > 0.85;
  const actions = Object.entries(load.actions).map(([action, rate], i) => {
    const base = [38, 120, 24][i] ?? 40;
    const mean = m.map((x) => round(base * (0.8 + 0.2 * wait(x)), 1));
    return {
      action,
      external: true,
      offered_per_s: m.map((x) => round(rate * x, 1)),
      attempts_per_s: m.map((x) => round(rate * x, 1)),
      served_per_s: m.map((x, k) => round(rate * x * (1 - (lost[k] ?? 0)), 1)),
      error_rate: lost.map((x) => round(x)),
      routes: [],
      mean_ms: mean,
      p50_ms: mean.map((x) => round(x * 0.8, 1)),
      p95_ms: mean.map((x) => round(x * 2.6, 1)),
      p99_ms: mean.map((x) => round(x * 4.2, 1)),
      p95_low_ms: mean.map((x, k) => round(x * 2.6 * (near(m[k] ?? 0) ? 0.8 : 1), 1)),
      p95_high_ms: mean.map((x, k) => round(x * 2.6 * (near(m[k] ?? 0) ? 1.3 : 1), 1)),
    };
  });
  const asked = actions.reduce((n, a) => n + a.offered_per_s.reduce((x, y) => x + y, 0), 0) * step;
  const served = actions.reduce((n, a) => n + a.served_per_s.reduce((x, y) => x + y, 0), 0) * step;
  const p95 = Math.max(0, ...actions.flatMap((a) => a.p95_ms));
  const worst = actions.find((a) => a.p95_ms.includes(p95))?.action ?? null;
  const need = top * full;
  const fixes = [
    {
      do: "Use a larger class for db primary: db.r6g.large",
      setting: "instance_class",
      value: 2,
      instance_class: "db.r6g.large",
      holds: need < 2.4,
      then: need < 2.4 ? null : "the same limit is full again later",
      usd_per_month: "87.00",
    },
    {
      do: "Keep sessions in a cache, so 2 of 5 writes never reach db primary",
      setting: "cache",
      value: 1,
      instance_class: null,
      holds: need < 1.7,
      then: need < 1.7 ? null : "db primary is still full at the peak",
      usd_per_month: "35.00",
    },
  ];
  const findings: LoadFinding[] =
    first < 0
      ? []
      : [
          {
            kind: "overloaded",
            severity: "breaks",
            at_s: times[first] ?? 0,
            lasts_s: hours,
            address: db,
            members: [],
            limit: "writes",
            label: "writes per second of db primary",
            message: `db primary is asked for ${String(Math.round(need * 100))}% of the writes it can take, so requests wait and then fail.`,
            worst: need,
            unit: "share",
            actions: Object.keys(load.actions),
            caused_by: null,
            fixes,
          },
          {
            kind: "errors",
            severity: "breaks",
            at_s: times[Math.min(POINTS - 1, first + 1)] ?? 0,
            lasts_s: Math.max(0, hours - step),
            address: null,
            members: [],
            limit: null,
            label: null,
            message: `Up to ${String(Math.round(Math.max(...lost) * 100))}% of the requests fail.`,
            worst: Math.max(...lost),
            unit: "share",
            actions: Object.keys(load.actions),
            caused_by: 0,
            fixes: [],
          },
        ];
  const hourly = (estimate.total_monthly || 0) / 730;
  const n = Math.min(168, Math.max(1, Math.round(duration / 3600)));
  const usd = Array.from({ length: n }, (_, i) => {
    const k = Math.min(POINTS - 1, Math.floor((i / n) * POINTS));
    return round(hourly * (0.72 + 0.28 * (m[k] ?? 1)), 4);
  });
  const total = usd.reduce((a, b) => a + b, 0);
  const repeats = p.kind === "day" || p.kind === "week";
  return {
    profile: {
      kind: p.kind,
      duration_s: duration,
      step_s: step,
      repeats,
      mean: round(m.reduce((a, b) => a + b, 0) / POINTS),
      peak: round(top),
      peak_at_s: times[topAt] ?? 0,
    },
    summary: {
      requests: Math.round(asked),
      failed: Math.round(asked - served),
      error_rate: asked ? round(1 - served / asked) : 0,
      worst_p95_ms: p95,
      worst_action: worst,
      first_problem: findings[0]?.message ?? null,
      holds: !findings.length,
    },
    events: [],
    times_s: times,
    actions,
    limits: limits.map(([address, limit, label, u]) => ({
      address,
      members: [],
      limit,
      label,
      use: m.map((x) => round(x * u)),
      lost: address === db ? lost.map((x) => round(x)) : m.map(() => 0),
      credits: null,
      capacity: null,
    })),
    pools: [],
    findings,
    survival: findings.length
      ? {
          steps: fixes.slice(0, need < 2.4 ? 1 : 2),
          holds: need < 4,
          usd_per_month: need < 2.4 ? "87.00" : "122.00",
        }
      : null,
    cost: {
      starts_s: usd.map((_, i) => i * 3600),
      usd: usd.map(String),
      total_usd: String(round(total, 2)),
      usd_per_month: repeats ? String(round((total / n) * 730, 2)) : null,
      steady_usd_per_month: String(round(hourly * 730, 2)),
      extra_usd: repeats ? null : String(round(Math.max(0, total - hourly * n), 2)),
      average_instances: {},
      per_instance_hour: {},
      note: "Requests, data and logs follow the load; servers cost the same all the time.",
    },
    assumptions: [
      {
        id: "cpu.variability",
        what: "Spread of the CPU work between requests",
        value: 1,
        unit: "of its average",
        basis: "assumed",
        note: "Set `variability` under `runtime` to change it.",
        url: null,
        read: null,
      },
    ],
    scaling: [],
    gaps: [["aws_instance.search", "CPU", "the definition does not say what a search costs"]],
  };
}

/** Response times of the sample's actions, at average load and at peak. */
export function latencyMock(load: Evaluation["load"]): NonNullable<Evaluation["load"]["latency"]> {
  const peak = load.resources["aws_db_instance.main"]?.peak_utilisation ?? 0.2;
  return Object.entries(load.actions).flatMap(([action, rate], i) =>
    (["average", "peak"] as const).map((when) => {
      const idle = [38, 120, 24][i] ?? 40;
      const use = when === "peak" ? peak : peak / (load.peak_factor || 1);
      const full = use >= 1 && action !== "view_image";
      const mean = idle * (0.8 + 0.2 / Math.max(0.05, 1 - Math.min(0.95, use)));
      const at = (x: number) => (full ? null : round(mean * x, 1));
      return {
        action,
        load: when,
        per_s: when === "peak" ? rate * load.peak_factor : rate,
        idle_ms: idle,
        mean_ms: at(1),
        p50_ms: at(0.8),
        p95_ms: at(2.6),
        p99_ms: at(4.2),
        certain: use <= 0.85,
        mean_low_ms: use > 0.85 ? at(0.8) : null,
        mean_high_ms: use > 0.85 ? at(1.3) : null,
        p95_low_ms: use > 0.85 ? at(2.1) : null,
        p95_high_ms: use > 0.85 ? at(3.4) : null,
        parts: [
          { name: "db primary", work_ms: idle * 0.6, queue_ms: mean - idle, share: 0.64 },
          { name: "api", work_ms: idle * 0.4, queue_ms: 0, share: 0.36 },
        ],
        limited_by: full ? ["writes per second of db primary"] : [],
        routes: [],
        complete: true,
      };
    }),
  );
}
